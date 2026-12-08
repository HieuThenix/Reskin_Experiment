"""Analyse a character's mesh + texture and write a body profile for paint_skin.py.

The profile (JSON, meant to be read and edited) records:
  meshes      mesh .asset paths, body first
  texture     the original texture the profile was measured on
  front       which way the character faces ('+z' is Unity's forward)
  height      [feet, top of head] in object space
  islands     every UV island: mesh, id, part label, 3D bounds, texel bounds
  landmarks   heights in object-space metres, same units as report.txt where clothing changes: shirt_bottom,
              belt_bottom, neckline, sleeve_end, knee, boot_top, sole.
              First guesses come from usual blocky-character proportions;
              check them against report.txt and correct them.
  skin        reference skin colour and tolerance used for the skin/stain masks

Part labels: head, torso, arm_l, arm_r, leg_l, leg_r (left/right are the
character's own: +x is the character's right in Unity). Fix any wrong label by
editing "part" in the islands list.

usage: analyze_body.py texture.png out_dir body.asset [head.asset ...] [--front +z|-z] [--bins N]
  --bins  height bands in report.txt (default 40; use ~texture height/2 for texel-exact hems)
writes out_dir/profile.json, report.txt, views.png, uv_overlay.png, parts.png
"""
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

import texel_map as tm
import unity_mesh as um

PART_COLOURS = {'head': (230, 200, 60), 'torso': (220, 60, 60), 'arm_l': (60, 140, 230),
                'arm_r': (60, 200, 230), 'leg_l': (80, 190, 80), 'leg_r': (150, 220, 90),
                'other': (160, 160, 160)}

# landmark = part bottom + fraction of part height (measured on a typical blocky humanoid)
LANDMARK_RULES = {
    'neckline': ('torso', 0.79), 'shirt_bottom': ('torso', 0.37), 'belt_bottom': ('torso', 0.29),
    'sleeve_end': ('arm', 0.47), 'knee': ('leg', 0.62), 'boot_top': ('leg', 0.27),
    'sole': ('leg', 0.05),
}


def overlap(a0, a1, b0, b1, tol):
    """Fraction of the smaller range covered by the other (zero-length ranges count as points)."""
    inter = min(a1, b1) - max(a0, b0)
    small = min(a1 - a0, b1 - b0)
    if small <= tol:
        return 1.0 if inter >= -tol else 0.0
    return max(0.0, inter) / small


def label_islands(meshes, front):
    zs = -1 if front == '-z' else 1
    isl = []
    for mi, m in enumerate(meshes):
        ids = tm.uv_islands(m)
        for k in np.unique(ids):
            sel = ids == k
            P = m['pos'][m['tris'][sel]].reshape(-1, 3) * [1, 1, zs]
            uv = m['uv'][m['tris'][sel]].reshape(-1, 2)
            isl.append(dict(mesh=mi, island=int(k), tris=int(sel.sum()),
                            lo=P.min(0).round(4).tolist(), hi=P.max(0).round(4).tolist(),
                            uv=[float(uv[:, 0].min()), float(1 - uv[:, 1].max()),
                                float(uv[:, 0].max()), float(1 - uv[:, 1].min())]))
    allp = np.concatenate([m['pos'] for m in meshes])
    H = float(allp[:, 1].max() - allp[:, 1].min())
    tol = 0.02 * H

    # group islands that cover the same x/y box (front + back halves, plus soles)
    n = len(isl)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(n):
        for j in range(i + 1, n):
            a, b = isl[i], isl[j]
            if (overlap(a['lo'][0], a['hi'][0], b['lo'][0], b['hi'][0], tol) > 0.8 and
                    overlap(a['lo'][1], a['hi'][1], b['lo'][1], b['hi'][1], tol) > 0.8):
                parent[find(i)] = find(j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    boxes = []
    for g in groups.values():
        lo = np.min([isl[i]['lo'] for i in g], 0)
        hi = np.max([isl[i]['hi'] for i in g], 0)
        area = sum(isl[i]['tris'] for i in g)
        boxes.append(dict(members=g, lo=lo, hi=hi, area=area))

    y0 = allp[:, 1].min()
    head = max(boxes, key=lambda b: b['hi'][1])
    rest = [b for b in boxes if b is not head]
    legs = [b for b in rest if b['hi'][1] < y0 + 0.5 * H]
    upper = [b for b in rest if b not in legs]
    torso = max(upper, key=lambda b: b['area'] / (1 + abs((b['lo'][0] + b['hi'][0]) / 2) * 10)) if upper else None
    for b in boxes:
        cx = (b['lo'][0] + b['hi'][0]) / 2
        side = '_r' if cx > 0 else '_l'      # +x is the character's right hand
        if b is head:
            name = 'head'
        elif b is torso:
            name = 'torso'
        elif b in legs:
            name = 'leg' + side
        elif b in upper:
            name = 'arm' + side
        else:
            name = 'other'
        for i in b['members']:
            isl[i]['part'] = name
    return isl, [float(y0), float(y0 + H)]


def part_ranges(islands):
    pr = {}
    for d in islands:
        p = d['part']
        lo, hi = np.array(d['lo']), np.array(d['hi'])
        if p in pr:
            pr[p] = (np.minimum(pr[p][0], lo), np.maximum(pr[p][1], hi))
        else:
            pr[p] = (lo, hi)
    return pr


def guess_landmarks(islands):
    pr = part_ranges(islands)
    out = {}
    for name, (part, f) in LANDMARK_RULES.items():
        keys = [k for k in pr if k == part or k.startswith(part + '_')]
        if not keys:
            continue
        lo = min(pr[k][0][1] for k in keys)
        hi = max(pr[k][1][1] for k in keys)
        out[name] = round(float(lo + f * (hi - lo)), 3)
    return out


def skin_reference(tex):
    rgb = np.asarray(tex.convert('RGB'), np.float32)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    m = (r > 140) & (r - b > 60) & (r > g)
    if m.sum() < 10:
        return [224, 160, 122]
    return np.median(rgb[m], 0).round().astype(int).tolist()


def colour_report(meshes, islands, tex, front, H, bins=40):
    """Mean colour per height band on the front faces of each part, plus the biggest jumps."""
    T = tm.texel_map(meshes, tex.size)
    zs = -1 if front == '-z' else 1
    rgb = np.asarray(tex.convert('RGB'), np.float32)
    lut = {(d['mesh'], d['island']): d['part'] for d in islands}
    part = np.full(T['hit'].shape, '', object)
    for (mi, k), p in lut.items():
        part[(T['mesh'] == mi) & (T['isl'] == k)] = p
    y = T['pos'][..., 1]
    fr = T['hit'] & (T['nrm'][..., 2] * zs > 0.7)
    lines = []
    step = H / bins
    for p in sorted(set(lut.values())):
        m = fr & (part == p)
        if m.sum() < 5:
            continue
        ys, cs = y[m], rgb[m]
        lines.append(f'== {p} (front faces)   height: mean colour  [texels]')
        prev, jumps = None, []
        for top in np.arange(ys.max(), ys.min() - step, -step):
            s = (ys <= top) & (ys > top - step)
            if not s.any():
                continue
            c = cs[s].mean(0)
            lines.append(f'  {top:6.3f}: {c.astype(int).tolist()}  [{int(s.sum())}]')
            if prev is not None:
                jumps.append((float(np.abs(c - prev).sum()), top))
            prev = c
        big = sorted(jumps, reverse=True)[:5]
        lines.append('  biggest colour changes at: ' +
                     ', '.join(f'{t:.3f} (Δ{d:.0f})' for d, t in sorted(big, key=lambda j: -j[1])))
    return '\n'.join(lines), T, part


def parts_image(T, part, size, scale):
    img = Image.new('RGB', size, (30, 30, 30))
    px = np.zeros(T['hit'].shape + (3,), np.uint8)
    for p, c in PART_COLOURS.items():
        px[part == p] = c
    img = Image.fromarray(px).resize((size[0] * scale, size[1] * scale), Image.NEAREST)
    dr = ImageDraw.Draw(img)
    for p in PART_COLOURS:
        ys, xs = np.nonzero(part == p)
        if len(xs):
            dr.text((xs.mean() * scale - 12, ys.mean() * scale - 5), p, fill=(0, 0, 0))
    return img


def main(argv):
    front = '+z'
    bins = 40
    if '--bins' in argv:
        i = argv.index('--bins')
        bins = int(argv[i + 1])
        del argv[i:i + 2]
    if '--front' in argv:
        i = argv.index('--front')
        front = argv[i + 1]
        del argv[i:i + 2]
    zup = 0
    if '--zup' in argv:
        i = argv.index('--zup')
        zup = int(argv[i + 1])
        del argv[i:i + 2]
    tex_p, out_dir, *mesh_ps = argv
    os.makedirs(out_dir, exist_ok=True)
    tex = Image.open(tex_p)
    meshes = [um.load(p, zup) for p in mesh_ps]
    islands, height = label_islands(meshes, front)
    H = height[1] - height[0]
    profile = dict(
        texture=os.path.abspath(tex_p), texture_size=list(tex.size),
        meshes=[os.path.abspath(p) for p in mesh_ps], front=front, zup=zup, height=height,
        landmarks=guess_landmarks(islands),
        landmarks_status='guessed from proportions - check against report.txt and views.png',
        skin=dict(color=skin_reference(tex), tol=60),
        islands=islands)
    with open(os.path.join(out_dir, 'profile.json'), 'w') as f:
        json.dump(profile, f, indent=1)
    report, T, part = colour_report(meshes, islands, tex, front, H, bins)
    pr = part_ranges(islands)
    head = ['parts (object-space bounds, metres):']
    for p, (lo, hi) in sorted(pr.items()):
        head.append(f'  {p:6s} x {lo[0]:+.3f}..{hi[0]:+.3f}  y {lo[1]:+.3f}..{hi[1]:+.3f}  z {lo[2]:+.3f}..{hi[2]:+.3f}')
    head.append('guessed landmarks: ' + json.dumps(profile['landmarks']))
    head.append(f'texture coverage: {T["hit"].mean():.1%} of texels are painted on the mesh')
    with open(os.path.join(out_dir, 'report.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(head) + '\n\n' + report + '\n')
    um.views(meshes, tex, front=front).save(os.path.join(out_dir, 'views.png'))
    um.uv_overlay(meshes, tex).save(os.path.join(out_dir, 'uv_overlay.png'))
    parts_image(T, part, tex.size, max(1, 512 // max(tex.size))).save(os.path.join(out_dir, 'parts.png'))
    print('\n'.join(head))
    print('wrote profile.json, report.txt, views.png, uv_overlay.png, parts.png to', out_dir)


if __name__ == '__main__':
    main(sys.argv[1:])
