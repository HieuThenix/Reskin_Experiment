"""Paint a new skin onto a character texture from a design file, keeping the UV layout.

Every texel is traced back to the point on the body it paints (texel_map.py), so a
design can say "plaid on the torso above the belt" and the result lines up on the
model however the texture is laid out.

usage: paint_skin.py profile.json design.json out.png [--preview DIR] [--texture IN.png]
  profile.json  from analyze_body.py (meshes, parts, landmarks, skin colour)
  design.json   ordered layers; see design-format.md
  --texture     paint over a different source texture than the profile's
  --preview     also write DIR/views.png (new skin) and DIR/compare.png (old above new)
"""
import json
import re
import sys

import numpy as np
from PIL import Image
from scipy import ndimage

import texel_map as tm
import unity_mesh as um


# ------------------------------------------------------------------ context
class Body:
    def __init__(self, profile, tex):
        self.p = profile
        self.orig = np.asarray(tex.convert('RGBA'), np.float32)
        self.h, self.w = self.orig.shape[:2]
        self.meshes = [um.load(m, profile.get('zup', 0)) for m in profile['meshes']]
        T = tm.texel_map(self.meshes, (self.w, self.h))
        zs = -1.0 if profile.get('front', '+z') == '-z' else 1.0
        self.hit = T['hit']
        self.pos = T['pos'] * [1, 1, zs]
        self.nrm = T['nrm'] * [1, 1, zs]
        self.y0, self.y1 = profile['height']
        self.H = self.y1 - self.y0
        self.lm = profile.get('landmarks', {})

        # part label per texel, and part-local coordinates
        self.part = np.full(self.hit.shape, '', object)
        ranges = {}
        for d in profile['islands']:
            m = (T['mesh'] == d['mesh']) & (T['isl'] == d['island'])
            self.part[m] = d['part']
            lo, hi = np.array(d['lo']), np.array(d['hi'])
            r = ranges.get(d['part'])
            ranges[d['part']] = (lo, hi) if r is None else (np.minimum(r[0], lo), np.maximum(r[1], hi))
        self.py = np.zeros(self.hit.shape, np.float32)
        lx = np.zeros(self.hit.shape, np.float32)
        lz = np.zeros(self.hit.shape, np.float32)
        for name, (lo, hi) in ranges.items():
            m = self.part == name
            c, half = (lo + hi) / 2, np.maximum((hi - lo) / 2, 1e-6)
            self.py[m] = (self.pos[m, 1] - lo[1]) / (2 * half[1])
            lx[m] = (self.pos[m, 0] - c[0]) / half[0]
            lz[m] = (self.pos[m, 2] - c[2]) / half[2]
        self.ax = np.abs(self.nrm).argmax(-1)
        self.across = np.where(self.ax == 0, lz, lx)
        # 2D coordinates on each face, in units of body height (for patterns)
        P = self.pos / self.H
        self.fu = np.where(self.ax == 0, P[..., 2], P[..., 0])
        self.fv = np.where(self.ax == 1, P[..., 2], P[..., 1])
        self.density = self._texel_density()

        rgb = self.orig[..., :3]
        self.lum = rgb @ np.array([0.299, 0.587, 0.114], np.float32)
        mx, mn = rgb.max(-1), rgb.min(-1)
        self.sat = (mx - mn) / np.maximum(mx, 1)
        d = np.maximum(mx - mn, 1e-6)
        r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
        self.hue = np.where(mx == r, ((g - b) / d) % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) * 60
        skin = profile.get('skin', {})
        self.skin_ref = np.array(skin.get('color', [224, 160, 122]), np.float32)
        self.skin_tol = skin.get('tol', 60)
        self.rng_fine = self._hash(np.indices((self.h, self.w)).transpose(1, 2, 0), 1)
        q = np.floor(self.pos / self.H * self.density / 2)
        self.rng_coarse = self._hash(q, 2)
        self.masks = self._masks()

    def _texel_density(self):
        """Texels per body height, from the body mesh's UV area vs surface area."""
        m = self.meshes[0]
        P, U = m['pos'][m['tris']], m['uv'][m['tris']] * [self.w, self.h]
        a3 = np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=1)
        e1, e2 = U[:, 1] - U[:, 0], U[:, 2] - U[:, 0]
        a2 = np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])
        ok = a3 > 1e-9
        return float(np.sqrt(np.median(a2[ok] / a3[ok]))) * self.H

    @staticmethod
    def _hash(q, seed):
        q = q.astype(np.int64)
        h = (q[..., 0] * 73856093) ^ (q[..., 1] * 19349663) ^ (seed * 2654435761)
        if q.shape[-1] > 2:
            h ^= q[..., 2] * 83492791
        h = (h ^ (h >> 13)) * 1274126177
        return ((h & 0xFFFF) / 32767.5 - 1.0).astype(np.float32)

    def _masks(self):
        rgb = self.orig[..., :3]
        r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
        dist = np.sqrt(((rgb - self.skin_ref) ** 2).sum(-1))
        skin = self.hit & ((dist < self.skin_tol) | ((r > 140) & (r - b > 60) & (r > g)))
        head = self.part == 'head'
        whites = head & (r > 150) & (g > 150) & (b > 150) & (self.sat < 0.3)
        pupils = head & (self.lum < 18) & (self.sat < 0.25)
        eyes = ndimage.binary_dilation(whites, structure=np.ones((1, 3), bool), iterations=2) | pupils
        hair = head & ~skin & ~eyes & (self.lum < self.p.get('hair_lum_max', 95))
        return dict(skin=skin, not_skin=self.hit & ~skin, eyes=eyes, hair=hair,
                    stain=self.hit & (dist > 45), all=self.hit.copy())

    # -------------------------------------------------------------- expressions
    def y_of(self, e):
        """Landmark expression -> object-space height. Numbers are fractions of body height from the feet."""
        if e is None:
            return None
        if isinstance(e, (int, float)):
            return self.y0 + e * self.H
        m = re.fullmatch(r'\s*([a-z_]+)\s*(?:([+-])\s*([0-9.]+))?\s*', e)
        if not m or m.group(1) not in self.lm:
            raise ValueError(f'unknown landmark expression {e!r}; landmarks: {sorted(self.lm)}')
        y = self.lm[m.group(1)]
        if m.group(2):
            y += (1 if m.group(2) == '+' else -1) * float(m.group(3)) * self.H
        return y


FACES = {'front': (2, 1), 'back': (2, -1), 'right': (0, 1), 'left': (0, -1), 'top': (1, 1), 'bottom': (1, -1)}


def face_mask(B, names):
    m = np.zeros(B.hit.shape, bool)
    for n in names:
        if n == 'sides':
            m |= B.ax == 0
            continue
        axis, sign = FACES[n]
        m |= (B.ax == axis) & (np.sign(B.nrm[..., axis]) == sign)
    return m


def in_range(v, rng):
    lo, hi = rng
    m = np.ones(v.shape, bool)
    if lo is not None:
        m &= v >= lo
    if hi is not None:
        m &= v < hi
    return m


def row_period(B, m, rp):
    """Like y_period, but counted in texel rows, so a pattern lands exactly on the pixels even
    where rows are unevenly spaced on the body. Rows are counted per part and face, upwards
    from the first row at or above `from`; a row is on when (k - offset) % period < on."""
    start = B.y_of(rp.get('from', 0.0))
    keep = np.zeros(m.shape, bool)
    for part in np.unique(B.part[m]):
        for axis in range(3):
            for sign in (-1, 1):
                g = B.hit & (B.part == part) & (B.ax == axis) & (np.sign(B.nrm[..., axis]) == sign)
                gm = g & m
                if not gm.any():
                    continue
                rows = np.unique(np.nonzero(g)[0])
                ys = np.array([B.pos[r, g[r], 1].mean() for r in rows])
                order = np.argsort(ys)
                k = np.arange(len(rows)) - np.searchsorted(ys[order], start)
                on = ((k - rp.get('offset', 0)) % rp['period']) < rp['on']
                sel = np.zeros(m.shape[0], bool)
                sel[rows[order][on]] = True
                keep |= gm & sel[:, None]
    return ~keep & m if rp.get('invert') else keep


def region(B, spec, named):
    m = B.hit.copy()
    if 'any' in spec:
        u = np.zeros(m.shape, bool)
        for s in spec['any']:
            u |= region(B, s, named)
        m &= u
    if 'parts' in spec:
        pm = np.zeros(m.shape, bool)
        for p in spec['parts']:
            pm |= (B.part == p) | np.char.startswith(B.part.astype(str), p + '_')
        m &= pm
    if 'faces' in spec:
        m &= face_mask(B, spec['faces'])
    if 'not_faces' in spec:
        m &= ~face_mask(B, spec['not_faces'])
    if 'y' in spec:
        lo, hi = (B.y_of(e) for e in spec['y'])
        m &= in_range(B.pos[..., 1], (lo, hi))
    if 'py' in spec:
        m &= in_range(B.py, spec['py'])
    if 'across' in spec:
        m &= in_range(B.across, spec['across'])
    if 'across_abs' in spec:
        m &= in_range(np.abs(B.across), spec['across_abs'])
    if 'y_period' in spec:
        yp = spec['y_period']
        start = B.y_of(yp.get('from', 0.0))
        ph = ((B.pos[..., 1] - start) / B.H) % yp['period']
        on = ph < yp['on']
        m &= ~on if yp.get('invert') else on
    if 'row_period' in spec:
        m &= row_period(B, m, spec['row_period'])
    if 'mask' in spec:
        for k in ([spec['mask']] if isinstance(spec['mask'], str) else spec['mask']):
            m &= B.masks[k]
    if 'orig' in spec:
        o = spec['orig']
        if 'lum' in o:
            m &= in_range(B.lum, o['lum'])
        if 'sat' in o:
            m &= in_range(B.sat, o['sat'])
        if 'hue' in o:
            lo, hi = o['hue']
            m &= ((B.hue >= lo) & (B.hue < hi)) if lo <= hi else ((B.hue >= lo) | (B.hue < hi))
        if o.get('blue_dominant'):
            m &= B.orig[..., 2] > B.orig[..., 0]
    for n in spec.get('not', []):
        m &= ~named[n]
    if 'touching' in spec:
        m &= ndimage.binary_dilation(named[spec['touching']], iterations=spec.get('touch_px', 1))
    return m


# ------------------------------------------------------------------ fills
def noisy(B, col, m, f):
    a, c = f.get('noise', 0.07), f.get('coarse', 0.04)
    k = 1 + B.rng_fine[m] * a + B.rng_coarse[m] * c
    return np.clip(np.asarray(col, np.float32) * k[:, None], 0, 255)


def apply_fill(B, canvas, m, f):
    t = f['type']
    if t == 'keep':
        canvas[m] = B.orig[m, :3]
    elif t == 'solid':
        col = np.broadcast_to(np.asarray(f['color'], np.float32), (m.sum(), 3)).copy()
        if f.get('pattern') == 'twill':
            k = (np.floor(B.fu[m] * B.density) + np.floor(B.fv[m] * B.density)) % 3 == 0
            col[k] *= f.get('twill_dark', 0.9)
        canvas[m] = noisy(B, col, m, f)
    elif t in ('plaid', 'check'):
        cols = np.asarray(f['colors'], np.float32)
        half = f['period'] / 2
        su = np.floor(B.fu[m] / half).astype(int) & 1
        sv = np.floor(B.fv[m] / half).astype(int) & 1
        lvl = su + sv if t == 'plaid' else (su ^ sv)
        canvas[m] = noisy(B, cols[np.minimum(lvl, len(cols) - 1)], m, f)
    elif t == 'stripes':
        cols = np.asarray(f['colors'], np.float32)
        coord = B.fv[m] if f.get('direction', 'horizontal') == 'horizontal' else B.fu[m]
        idx = np.floor(coord / (f['period'] / len(cols))).astype(int) % len(cols)
        canvas[m] = noisy(B, cols[idx], m, f)
    elif t == 'ramp':
        dark, light = np.asarray(f['dark'], np.float32), np.asarray(f['light'], np.float32)
        x = np.clip(B.lum[m] / f.get('lum_max', 80), 0, 1) ** f.get('gamma', 1.0)
        canvas[m] = dark + (light - dark) * x[:, None]
    elif t == 'tint':
        canvas[m] = np.clip(canvas[m] * f.get('mul', 1.0) + f.get('add', 0.0), 0, 255)
    elif t == 'skin':
        # per part, use the median of that part's original skin so new bare areas match nearby skin
        nz = {'noise': f.get('noise', 0.03), 'coarse': f.get('coarse', 0.02)}
        for p in np.unique(B.part[m]):
            pm = m & (B.part == p)
            ref = B.orig[(B.part == p) & B.masks['skin'] & ~m, :3]
            col = np.median(ref, 0) if len(ref) >= 10 else B.skin_ref
            if 'color' in f:
                col = np.asarray(f['color'], np.float32)
            canvas[pm] = noisy(B, col, pm, nz)
    elif t == 'fade':
        c = B.y_of(f['center'])
        k = np.exp(-((B.pos[m, 1] - c) / (f['width'] * B.H)) ** 2)
        k = np.where(k > f.get('cutoff', 0.3), k * f.get('strength', 0.6), 0)[:, None]
        canvas[m] = canvas[m] * (1 - k) + noisy(B, f['color'], m, f) * k
    else:
        raise ValueError(f'unknown fill type {t!r}')


# ------------------------------------------------------------------ main
def paint(B, design, log=print):
    canvas = B.orig[..., :3].copy()
    named = {}
    for i, layer in enumerate(design['layers']):
        if layer.get('off'):
            continue
        m = region(B, layer.get('region', {}), named)
        if 'name' in layer:
            named[layer['name']] = m
        n = int(m.sum())
        label = layer.get('name') or layer.get('note') or f"layer {i}"
        if n == 0:
            log(f'  WARNING {label}: region is empty')
        else:
            apply_fill(B, canvas, m, layer['fill'])
            log(f'  {label}: {n} texels')
    # fill the gutters between islands from the nearest painted texel (no seam bleed)
    idx = ndimage.distance_transform_edt(~B.hit, return_distances=False, return_indices=True)
    canvas[~B.hit] = canvas[idx[0][~B.hit], idx[1][~B.hit]]
    return np.dstack([canvas.round().clip(0, 255), B.orig[..., 3]]).astype(np.uint8)


def main(argv):
    opts = {}
    for flag in ('--preview', '--texture'):
        if flag in argv:
            i = argv.index(flag)
            opts[flag] = argv[i + 1]
            del argv[i:i + 2]
    prof_p, design_p, out_p = argv
    profile = json.load(open(prof_p, encoding='utf-8'))
    design = json.load(open(design_p, encoding='utf-8'))
    tex = Image.open(um.resolve(opts.get('--texture', profile['texture'])))
    B = Body(profile, tex)
    print(f"painting {design.get('name', design_p)} ({tex.size[0]}x{tex.size[1]}, "
          f"{B.density:.0f} texels per body height)")
    res = Image.fromarray(paint(B, design), 'RGBA')
    import os
    os.makedirs(os.path.dirname(os.path.abspath(out_p)), exist_ok=True)
    res.save(out_p)
    print('saved', out_p)
    if '--preview' in opts:
        d = opts['--preview']
        os.makedirs(d, exist_ok=True)
        new = um.views(B.meshes, res, front=profile.get('front', '+z'))
        old = um.views(B.meshes, tex, front=profile.get('front', '+z'))
        new.save(os.path.join(d, 'views.png'))
        cmp_ = Image.new('RGBA', (new.width, new.height * 2))
        cmp_.paste(old, (0, 0))
        cmp_.paste(new, (0, new.height))
        cmp_.save(os.path.join(d, 'compare.png'))
        print('previews in', d)


if __name__ == '__main__':
    main(sys.argv[1:])
