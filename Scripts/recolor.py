#!/usr/bin/env python3
"""Recolour icons and sprite sheets while keeping their shading.

Say what the new colours should be in one of three ways:
  --map SRC:DST    hue rule, no textures needed. Each side is a hue arc in degrees.
                   SRC runs in increasing hue and may wrap past 360, e.g. 270-45 is
                   violet -> pink -> red -> peach. DST takes the short way round.
                   Example: --map 270-45:200-155 turns lavender..peach into sky..mint.
                   Repeat --map for several rules.
  --hue-shift DEG  rotate the hue of every coloured pixel
  --tex A B        learn the change from two UV-aligned textures (the original method)

Decisions are made per region (an area enclosed by transparency or dark outlines),
so a button or icon is recoloured as a whole or left alone, never split in two.
A region is recoloured when most of its colour is in the --sat range (pastel by
default) and some of it is on the rule's source hues; inside it, only colours on
those hues actually change.

Every run writes, next to each output image:
  <name>_preview.png  before | after, flagged regions boxed (red = only partly
                      changed or hues just outside the rule, magenta = possible two-tone sprite, yellow = borderline)
  <name>_report.txt   per-region decisions and flags

usage: recolor.py (--map SRC:DST | --hue-shift DEG | --tex A B) -o OUT_DIR image [...]
"""
import argparse
import os
import sys

import numpy as np
import scipy.ndimage as nd
from PIL import Image, ImageDraw

F = np.float32


# ---------------------------------------------------------------- colour maths
def srgb_to_lab(rgb):
    rgb = rgb.astype(F) / 255.0
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124, 0.3576, 0.1805],
                  [0.2126, 0.7152, 0.0722],
                  [0.0193, 0.1192, 0.9505]], F)
    xyz = lin @ m.T / np.array([0.95047, 1.0, 1.08883], F)
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16,
                     500 * (f[..., 0] - f[..., 1]),
                     200 * (f[..., 1] - f[..., 2])], -1).astype(F)


def lab_to_srgb(lab):
    fy = (lab[..., 0] + 16) / 116
    f = np.stack([fy + lab[..., 1] / 500, fy, fy - lab[..., 2] / 200], -1)
    xyz = np.where(f ** 3 > 0.008856, f ** 3, (f - 16 / 116) / 7.787)
    xyz = xyz * np.array([0.95047, 1.0, 1.08883], F)
    m = np.array([[3.2406, -1.5372, -0.4986],
                  [-0.9689, 1.8758, 0.0415],
                  [0.0557, -0.2040, 1.0570]], F)
    lin = np.clip(xyz @ m.T, 0, 1)
    rgb = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * lin ** (1 / 2.4) - 0.055)
    return np.clip(rgb * 255 + 0.5, 0, 255)


def rgb_to_hsv(rgb):
    rgb = rgb.astype(F) / 255.0
    mx, mn = rgb.max(-1), rgb.min(-1)
    d = mx - mn
    s = np.where(mx > 0, d / np.maximum(mx, 1e-6), 0)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    dd = np.maximum(d, 1e-6)
    h = np.where(mx == r, ((g - b) / dd) % 6,
        np.where(mx == g, (b - r) / dd + 2, (r - g) / dd + 4)) * 60
    return np.where(d > 0, h, 0).astype(F), s.astype(F), mx.astype(F)


def hsv_to_rgb(h, s, v):
    h = (h % 360) / 60
    c = v * s
    x = c * (1 - np.abs(h % 2 - 1))
    z = np.zeros_like(h)
    i = np.floor(h).astype(int) % 6
    r = np.choose(i, [c, x, z, z, x, c])
    g = np.choose(i, [x, c, c, x, z, z])
    b = np.choose(i, [z, z, x, c, c, x])
    return (np.stack([r, g, b], -1) + (v - c)[..., None]) * 255


# ---------------------------------------------------------------- colour rules
def parse_arc(txt):
    a, b = (float(t) for t in txt.split('-'))
    return a % 360, b % 360


class HueRule:
    """Hue arcs -> per-pixel hue offset, feathered just outside the source arc."""

    def __init__(self, maps, shift, feather):
        self.rules = []
        for m in maps:
            src, dst = m.split(':')
            (a, b), (c, d) = parse_arc(src), parse_arc(dst)
            span = (b - a) % 360 or 360
            dspan = (d - c + 180) % 360 - 180          # short way round
            self.rules.append((a, span, c, dspan))
        self.shift = shift
        self.feather = feather

    def edge_dist(self, h):
        """Degrees from h to the nearest end of any source arc (0 for --hue-shift)."""
        if self.shift is not None:
            return np.full_like(h, 999)
        d = np.full_like(h, 999)
        for a, span, _, _ in self.rules:
            d = np.minimum(d, np.minimum((a - h) % 360, (h - (a + span)) % 360))
        return d

    def offsets(self, h):
        """Return (offset in degrees, weight 0..1, inside-arc mask)."""
        if self.shift is not None:
            one = np.ones_like(h)
            return np.full_like(h, self.shift), one, one.astype(bool)
        off = np.zeros_like(h); w = np.zeros_like(h); inside = np.zeros(h.shape, bool)
        for a, span, c, dspan in self.rules:
            t = ((h - a) % 360) / span
            ins = t <= 1
            o_in = (c + t * dspan) - (a + t * span)
            # just outside the arc: use the nearest end's offset, fading out
            d_lo = (a - h) % 360
            d_hi = (h - (a + span)) % 360
            o_end = np.where(d_lo < d_hi, c - a, (c + dspan) - (a + span))
            wf = np.clip(1 - np.minimum(d_lo, d_hi) / max(self.feather, 1e-6), 0, 1)
            o = np.where(ins, o_in, o_end)
            ww = np.where(ins, 1.0, wf)
            take = ww > w
            off = np.where(take, o, off); w = np.where(take, ww, w)
            inside |= ins
        return off, w.astype(F), inside


# ---------------------------------------------------------------- texture mode
def texture_delta(tex_a, tex_b, lab_flat, k=96, topk=4, l_weight=0.35, max_dist=18.0):
    rng = np.random.default_rng(0)
    a = np.asarray(Image.open(tex_a).convert('RGBA').resize((512, 512), Image.NEAREST))
    b = np.asarray(Image.open(tex_b).convert('RGBA').resize((512, 512), Image.NEAREST))
    keep = (a[..., 3] > 128).reshape(-1)
    la = srgb_to_lab(a[..., :3]).reshape(-1, 3)[keep]
    lb = srgb_to_lab(b[..., :3]).reshape(-1, 3)[keep]
    x = np.concatenate([la, lb], 1)[rng.choice(len(la), min(40000, len(la)), replace=False)]
    cent = x[rng.choice(len(x), k, replace=False)].copy()
    for _ in range(25):
        lab = ((x[:, None] - cent[None]) ** 2).sum(-1).argmin(1)
        for j in range(k):
            sel = x[lab == j]
            if len(sel):
                cent[j] = sel.mean(0)
    ca, cb = cent[:, :3], cent[:, 3:]
    w = np.array([l_weight, 1, 1], F)
    delta = np.zeros_like(lab_flat); conf = np.zeros(len(lab_flat), F)
    for i in range(0, len(lab_flat), 100000):          # chunked: keeps memory flat
        f = lab_flat[i:i + 100000]
        d = np.sqrt((((f[:, None] - ca[None]) * w) ** 2).sum(-1))
        idx = np.argsort(d, 1)[:, :topk]
        dk = np.take_along_axis(d, idx, 1)
        wk = 1 / (dk + 1) ** 2; wk /= wk.sum(1, keepdims=True)
        dl = ((cb[idx] - ca[idx]) * wk[..., None]).sum(1)
        shade = f[:, :1] / np.maximum((ca[idx][..., 0] * wk).sum(1, keepdims=True), 5)
        dl[:, :1] *= np.clip(shade, 0.3, 1.5)
        delta[i:i + 100000] = dl
        conf[i:i + 100000] = np.clip(1 - (dk[:, 0] - max_dist / 2) / (max_dist / 2), 0, 1)
    return delta, conf


# ---------------------------------------------------------------- main work
def process(path, args, rule):
    im = np.asarray(Image.open(path).convert('RGBA'))
    rgb, alpha = im[..., :3], im[..., 3]
    H, W = alpha.shape
    h, s, v = rgb_to_hsv(rgb)
    lab = srgb_to_lab(rgb)
    chrom = (s > 0.08) & (v > 0.15) & (alpha > 16)

    # --- what each pixel would become, and how "theme-coloured" it is
    if rule is not None:
        off, wrule, inside = rule.offsets(h)
        new_rgb = hsv_to_rgb(h + off, np.clip(s * args.sat_scale, 0, 1), v)
        new_lab = srgb_to_lab(new_rgb)
        new_lab[..., 0] = lab[..., 0]                   # keep original lightness = shading
        pastel = chrom & (s >= args.sat[0]) & (s <= args.sat[1]) & (v >= args.min_bright)
        theme = chrom & inside
        edge = chrom & ~inside & (rule.edge_dist(h) <= 15)   # just outside the source hues
        wpix = wrule * (s > 0.03)
    else:
        delta, conf = texture_delta(args.tex[0], args.tex[1], lab.reshape(-1, 3))
        new_lab = lab + delta.reshape(lab.shape)
        conf = conf.reshape(H, W)
        pastel = chrom & (s >= args.sat[0]) & (s <= args.sat[1]) & (v >= args.min_bright)
        theme = chrom & (conf > 0.5)
        edge = np.zeros_like(theme)
        wpix = np.clip(conf * 2, 0, 1)
    del h

    # --- regions: areas enclosed by transparency or dark outlines
    body = (alpha > 16) & (v >= args.outline)
    reg, n = nd.label(body)
    size = np.bincount(reg.ravel(), minlength=n + 1)
    n_chrom = np.bincount(reg.ravel(), chrom.ravel(), n + 1)
    # score: share of the region's colour in the --sat range (is this a pastel sprite?)
    # arc:   share of its colour that the rule would change (does it carry theme colour?)
    score = np.bincount(reg.ravel(), pastel.ravel(), n + 1) / np.maximum(n_chrom, 1)
    arc = np.bincount(reg.ravel(), theme.ravel(), n + 1) / np.maximum(n_chrom, 1)
    big = size >= args.min_region; big[0] = False
    accept = big & (n_chrom >= 0.2 * size) & (score >= args.threshold) & (arc >= args.min_arc)

    # outlines, tiny bits and soft edges follow the nearest big region
    bigmask = big[reg]
    dist, (iy, ix) = nd.distance_transform_edt(~bigmask, return_indices=True)
    near = reg[iy, ix]
    acc_pix = np.where(bigmask, accept[reg],
                       np.where(dist <= args.snap, accept[near], False))
    for x0, y0, x1, y1 in args.protect:
        acc_pix[y0:y1, x0:x1] = False
    acc_pix &= alpha > 0

    wfinal = (acc_pix * wpix)[..., None]
    out_lab = lab * (1 - wfinal) + new_lab * wfinal
    out_rgb = lab_to_srgb(out_lab)
    out = np.dstack([out_rgb.astype(np.uint8), alpha])

    # --- checks
    changed = np.sqrt(((srgb_to_lab(out_rgb) - lab) ** 2).sum(-1)) > 2.5
    # PARTIAL: recoloured, yet most of its theme colour barely moved
    n_th = np.bincount(reg.ravel(), theme.ravel(), n + 1)
    chg_frac = np.bincount(reg.ravel(), (changed & theme).ravel(), n + 1) / np.maximum(n_th, 1)
    # MIXED: kept, but carries theme colour and touches a recoloured region -> likely one sprite in two tones
    near_acc = nd.distance_transform_edt(~(accept[reg] & bigmask)) <= args.snap
    touches = np.bincount(reg.ravel(), near_acc.ravel(), n + 1) > 0
    # EDGE: recoloured, but a fair share of its colour sits just outside the source hues
    edge_frac = np.bincount(reg.ravel(), edge.ravel(), n + 1) / np.maximum(n_chrom, 1)
    protected = np.zeros(n + 1, bool)
    pm = np.zeros((H, W), bool)
    for x0, y0, x1, y1 in args.protect:
        pm[y0:y1, x0:x1] = True
    protected[np.unique(reg[pm])] = True
    boxes = nd.find_objects(reg)
    rows = []
    for r in np.nonzero(big & (n_chrom >= 0.2 * size))[0]:
        flag = ''
        if protected[r]:
            decision = 'protected'
        else:
            decision = 'recolour' if accept[r] else 'keep'
            if accept[r] and chg_frac[r] < 0.6:
                flag = 'PARTIAL'
            elif accept[r] and edge_frac[r] > 0.15:
                flag = 'EDGE'
            elif not accept[r] and arc[r] >= args.min_arc and touches[r]:
                flag = 'MIXED'
            elif (abs(score[r] - args.threshold) < args.borderline
                  or (score[r] >= args.threshold and abs(arc[r] - args.min_arc) < 0.05)):
                flag = 'BORDERLINE'
        sl = boxes[r - 1]
        rows.append((flag, r, (sl[1].start, sl[0].start, sl[1].stop, sl[0].stop),
                     int(size[r]), score[r], arc[r], chg_frac[r], decision))
    rows.sort(key=lambda t: (t[0] == '', -t[3]))
    return out, im, rows


def write_checks(name, out_dir, before, after, rows, args):
    flagged = [r for r in rows if r[0]]
    with open(os.path.join(out_dir, name + '_report.txt'), 'w') as fh:
        n_rec = sum(r[7] == 'recolour' for r in rows)
        fh.write(f'{name}: {len(rows)} coloured regions, {n_rec} recoloured, '
                 f'{len(rows) - n_rec} kept/protected, {len(flagged)} flagged\n')
        fh.write('pastel = share of colour inside --sat; theme = share the colour rule changes\n'
                 'flags: PARTIAL = recoloured but under 60% of its theme colour changed;\n'
                 '       EDGE = recoloured, but over 15% of its colour is just outside the --map hues (widen the arc?);\n'
                 '       MIXED = kept, has theme colour and touches a recoloured region (two-tone sprite?);\n'
                 f'       BORDERLINE = pastel share within {args.borderline} of --threshold {args.threshold}, '
                 f'or theme share near --min-arc {args.min_arc}\n\n')
        fh.write(f'{"flag":<11}{"id":>6}  {"box x0,y0,x1,y1":<22}{"pixels":>8}{"pastel":>8}{"theme":>7}{"changed":>9}  decision\n')
        for flag, r, b, sz, sc, ar, cf, dec in rows:
            fh.write(f'{flag:<11}{r:>6}  {",".join(map(str, b)):<22}{sz:>8}{sc:>8.2f}{ar:>7.2f}{cf:>9.0%}  {dec}\n')

    # before | after on a neutral checkerboard, flagged regions boxed on both sides
    H, W = before.shape[:2]
    yy, xx = np.mgrid[:H, :W]
    board = np.where(((yy // 16 + xx // 16) % 2)[..., None] == 0, 200, 170).astype(np.uint8)
    board = Image.fromarray(np.dstack([board] * 3 + [np.full((H, W), 255, np.uint8)]))
    gap = max(20, W // 50)
    sheet = Image.new('RGBA', (W * 2 + gap, H), (60, 60, 68, 255))
    for i, img in enumerate((before, after)):
        tile = board.copy(); tile.alpha_composite(Image.fromarray(img))
        sheet.paste(tile, (i * (W + gap), 0))
    dr = ImageDraw.Draw(sheet)
    lw = max(2, W // 300)
    for flag, r, (x0, y0, x1, y1), *_ in flagged:
        col = {'PARTIAL': (255, 40, 40, 255), 'EDGE': (255, 40, 40, 255), 'MIXED': (255, 60, 220, 255)}.get(flag, (255, 210, 0, 255))
        for ox in (0, W + gap):
            dr.rectangle([x0 + ox - lw, y0 - lw, x1 + ox + lw, y1 + lw], outline=col, width=lw)
        dr.text((x0 + W + gap, max(0, y0 - 12 - lw)), str(r), fill=col)
    if sheet.width > 2400:
        sheet.thumbnail((2400, 2400 * sheet.height // sheet.width))
    sheet.save(os.path.join(out_dir, name + '_preview.png'))
    return len(flagged)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--map', action='append', metavar='SRC:DST', help='hue arc rule, e.g. 270-45:200-155')
    mode.add_argument('--hue-shift', type=float, metavar='DEG')
    mode.add_argument('--tex', nargs=2, metavar=('TEX_A', 'TEX_B'))
    p.add_argument('-o', '--out', required=True, help='output folder')
    p.add_argument('images', nargs='+')
    p.add_argument('--sat', type=float, nargs=2, default=(0.08, 0.6), metavar=('MIN', 'MAX'),
                   help='saturation range of sprites to recolour (default 0.08 0.6 = pastel; 0 1 = everything)')
    p.add_argument('--min-bright', type=float, default=0.45,
                   help='brightness (0-1) a colour needs to count toward --sat; keeps dark panels out (default 0.45)')
    p.add_argument('--sat-scale', type=float, default=1.0, help='multiply saturation of recoloured pixels')
    p.add_argument('--threshold', type=float, default=0.5, help='share of a region\'s colour that must be in --sat range (default 0.5)')
    p.add_argument('--min-arc', type=float, default=0.1, help='share of a region the rule must change to bother (default 0.1)')
    p.add_argument('--borderline', type=float, default=0.15, help='flag decisions this close to the threshold')
    p.add_argument('--outline', type=float, default=0.22, help='brightness below which pixels count as outline (0-1)')
    p.add_argument('--min-region', type=int, default=40, help='smaller regions follow their neighbours')
    p.add_argument('--snap', type=float, default=8, help='px within which outlines follow the nearest region')
    p.add_argument('--feather', type=float, default=15, help='degrees of soft fade outside a --map arc')
    p.add_argument('--protect', action='append', default=[], metavar='X0,Y0,X1,Y1',
                   help='rectangle to leave untouched (repeatable), e.g. avatars')
    args = p.parse_args()
    args.protect = [tuple(int(t) for t in r.split(',')) for r in args.protect]
    rule = None if args.tex else HueRule(args.map or [], args.hue_shift, args.feather)

    os.makedirs(args.out, exist_ok=True)
    total_flags = 0
    for path in args.images:
        out, before, rows = process(path, args, rule)
        name = os.path.splitext(os.path.basename(path))[0]
        Image.fromarray(out, 'RGBA').save(os.path.join(args.out, name + '.png'))
        nf = write_checks(name, args.out, before, out, rows, args)
        total_flags += nf
        n_rec = sum(r[7] == 'recolour' for r in rows)
        print(f'{name}: {n_rec}/{len(rows)} regions recoloured, {nf} flagged for review')
    sys.exit(0)


if __name__ == '__main__':
    main()