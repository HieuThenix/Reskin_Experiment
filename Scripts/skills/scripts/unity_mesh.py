"""Read a text-serialized Unity Mesh .asset and render it with a texture.

  load(path, zup=0)                           -> dict(pos, uv, tris); zup=+1/-1 turns a Z-up mesh Y-up
  resolve(path)                               -> path, or the one file with that name under ./Assets if it moved
  outward(mesh)                               -> per-triangle unit normals pointing out of the mesh
  render(meshes, tex, yaw, size, front)       -> PIL image, orthographic, z-buffered
  views(meshes, tex, size, front)             -> labelled sheet: front | right side | back
  uv_overlay(meshes, tex, scale)              -> texture upscaled with UV triangle edges drawn

Z-up meshes (exported from Blender etc. without axis conversion; report.txt shows the
body's long axis on z): pass zup=+1 or -1 (new z = zup * old y). Try -1 first; if the
face ends up in the back view, the other sign is right.

Camera conventions: Y is up, the character faces `front` ('+z' is Unity's forward).
yaw=0 looks at the character's face, so its right hand appears on the viewer's left.

Limits: text-serialized meshes only (no FBX, no binary or compressed meshes); all
submeshes use the one texture; material tiling/offset is ignored; alpha is cutout (>50%).

usage: unity_mesh.py texture.png out_dir mesh.asset [mesh.asset ...] [--front +z|-z] [--zup 1|-1]
  writes <out_dir>/views.png (front, right side, back) and <out_dir>/uv_overlay.png
"""
import os
import re
import sys

import numpy as np
from PIL import Image, ImageDraw

FMT = {0: ('<f4', 4), 1: ('<f2', 2), 2: ('u1', 1), 3: ('i1', 1), 4: ('<u2', 2),
       5: ('<i2', 2), 6: ('u1', 1), 7: ('i1', 1), 8: ('<u2', 2), 9: ('<i2', 2),
       10: ('<u4', 4), 11: ('<i4', 4)}
NORM = {2: 255.0, 3: 127.0, 4: 65535.0, 5: 32767.0}      # UNorm/SNorm formats


def resolve(path, must_contain=None):
    """Return path if it exists; otherwise look for a single file with the same name
    under ./Assets (Unity projects get reorganised; profiles keep absolute paths).
    must_contain: text a candidate must include (e.g. '--- !u!43 ' = Mesh for meshes,
    since a Sprite .asset can share a mesh's name and also has vertex data)."""
    if os.path.exists(path):
        return path
    name = os.path.basename(path.replace(chr(92), '/'))
    hits = []
    for root, _, files in os.walk('Assets'):
        if name in files:
            hits.append(os.path.join(root, name))
    if must_contain and len(hits) > 1:
        def has(p):
            with open(p, encoding='utf-8', errors='ignore') as f:
                return must_contain in f.read(200000)
        hits = [h for h in hits if has(h)]
    if len(hits) == 1:
        print(f'note: {path} moved, using {hits[0]}', file=sys.stderr)
        return hits[0]
    raise FileNotFoundError(f'{path} not found' + (f'; several candidates: {hits}' if hits else
                            ' (run from the Unity project root so ./Assets can be searched)'))


def load(path, zup=0):
    path = resolve(path, '--- !u!43 ')
    txt = open(path, encoding='utf-8').read()
    if 'm_VertexCount' not in txt:
        raise ValueError(f'{path}: not a text-serialized Unity Mesh asset')
    comp = re.search(r'm_MeshCompression: (\d+)', txt)
    if comp and int(comp.group(1)) != 0:
        raise ValueError(f'{path}: compressed mesh (m_MeshCompression != 0) is not supported')
    vcount = int(re.search(r'm_VertexCount: (\d+)', txt).group(1))
    idx_fmt = int(re.search(r'm_IndexFormat: (\d+)', txt).group(1))
    chans = re.findall(r'- stream: (\d+)\s+offset: (\d+)\s+format: (\d+)\s+dimension: (\d+)', txt)
    chans = [tuple(map(int, c)) for c in chans]
    data = bytes.fromhex(re.search(r'_typelessdata: ([0-9a-f]*)', txt).group(1))
    ib = bytes.fromhex(re.search(r'm_IndexBuffer: ([0-9a-f]*)', txt).group(1))

    strides = {}
    for s, off, f, d in chans:
        d &= 0xF                                    # high bits are flags
        if d:
            strides[s] = max(strides.get(s, 0), off + FMT[f][1] * d)
    starts, pos = {}, 0
    for s in sorted(strides):                       # streams are 16-byte aligned
        pos = (pos + 15) // 16 * 16
        starts[s] = pos
        pos += strides[s] * vcount

    def channel(i):
        s, off, f, d = chans[i]
        d &= 0xF
        if not d:
            return None
        dt, size = FMT[f]
        rec = np.frombuffer(data, np.uint8, strides[s] * vcount, starts[s]).reshape(vcount, strides[s])
        out = rec[:, off:off + size * d].copy().view(dt).reshape(vcount, d).astype(np.float32)
        return out / NORM[f] if f in NORM else out

    tris = np.frombuffer(ib, '<u2' if idx_fmt == 0 else '<u4').reshape(-1, 3).astype(int)
    uv = channel(4)
    if uv is None:
        raise ValueError(f'{path}: mesh has no UV0 channel')
    pos = channel(0)[:, :3]
    if zup:
        pos = np.stack([pos[:, 0], pos[:, 2], float(zup) * pos[:, 1]], 1).astype(np.float32)
    return dict(pos=pos, uv=uv[:, :2], tris=tris, name=os.path.basename(path))


def outward(m):
    """Triangle normals, flipped as a whole if they point into the mesh."""
    P = m['pos'][m['tris']]
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    n = np.where(ln > 0, n / np.maximum(ln, 1e-12), 0)
    c = P.mean(1)
    if (np.einsum('ij,ij->i', n, c - m['pos'].mean(0)) * ln[:, 0]).sum() < 0:
        n = -n
    return n.astype(np.float32)


def _yaw(deg):
    a = np.radians(deg)
    return np.array([[np.cos(a), 0, -np.sin(a)], [0, 1, 0], [np.sin(a), 0, np.cos(a)]], np.float32)


def render(meshes, tex, yaw=0.0, size=512, front='+z', light=(0.35, 0.6, 0.7)):
    t = np.asarray(tex.convert('RGBA'), np.float32)
    th, tw = t.shape[:2]
    rot = _yaw(yaw + (180 if front == '-z' else 0))
    allp = np.concatenate([m['pos'] for m in meshes])
    lo, hi = allp.min(0), allp.max(0)
    centre = (lo + hi) / 2
    scale = size * 0.92 / max((hi - lo)[1], (hi - lo)[0], (hi - lo)[2])
    img = np.zeros((size, size, 4), np.float32)
    zbuf = np.full((size, size), np.inf, np.float32)
    L = np.array(light, np.float32)
    L /= np.linalg.norm(L)
    for m in meshes:
        p = (m['pos'] - centre) @ rot.T
        nrm = outward(m) @ rot.T
        sx = -p[:, 0] * scale + size / 2      # camera on +z looking back: model +x is viewer's left
        sy = -p[:, 1] * scale + size / 2
        sz = -p[:, 2]                         # nearer = larger z
        for ti, tri in enumerate(m['tris']):
            n = nrm[ti]
            if not n.any():
                continue
            x, y, z, uv = sx[tri], sy[tri], sz[tri], m['uv'][tri]
            shade = 0.55 + 0.45 * max(0.0, float(n @ L)) + 0.1 * abs(n[1])
            x0, x1 = int(max(0, np.floor(x.min()))), int(min(size - 1, np.ceil(x.max())))
            y0, y1 = int(max(0, np.floor(y.min()))), int(min(size - 1, np.ceil(y.max())))
            if x1 < x0 or y1 < y0:
                continue
            gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
            d = (y[1] - y[2]) * (x[0] - x[2]) + (x[2] - x[1]) * (y[0] - y[2])
            if abs(d) < 1e-9:
                continue
            w0 = ((y[1] - y[2]) * (gx - x[2]) + (x[2] - x[1]) * (gy - y[2])) / d
            w1 = ((y[2] - y[0]) * (gx - x[2]) + (x[0] - x[2]) * (gy - y[2])) / d
            w2 = 1 - w0 - w1
            inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
            if not inside.any():
                continue
            zz = w0 * z[0] + w1 * z[1] + w2 * z[2]
            u = w0 * uv[0, 0] + w1 * uv[1, 0] + w2 * uv[2, 0]
            v = w0 * uv[0, 1] + w1 * uv[1, 1] + w2 * uv[2, 1]
            tx = np.clip((u % 1.0001) * tw, 0, tw - 1).astype(int)
            ty = np.clip((1 - v % 1.0001) * th, 0, th - 1).astype(int)
            col = t[ty, tx]
            zb = zbuf[y0:y1 + 1, x0:x1 + 1]
            ok = inside & (zz < zb) & (col[..., 3] > 127)
            zb[ok] = zz[ok]
            im = img[y0:y1 + 1, x0:x1 + 1]
            im[ok, :3] = col[ok, :3] * shade
            im[ok, 3] = 255
    return Image.fromarray(img.clip(0, 255).astype(np.uint8), 'RGBA')


def views(meshes, tex, size=512, front='+z', labels=('front', 'right side', 'back')):
    sheet = Image.new('RGBA', (size * 3, size + 20), (235, 235, 235, 255))
    dr = ImageDraw.Draw(sheet)
    for i, yaw in enumerate((0, 90, 180)):
        sheet.alpha_composite(render(meshes, tex, yaw, size, front), (i * size, 20))
        dr.text((i * size + 8, 4), labels[i], fill=(60, 60, 60, 255))
    return sheet


def uv_overlay(meshes, tex, scale=6, colours=((255, 255, 0), (0, 255, 255), (255, 0, 255))):
    w, h = tex.size
    scale = max(1, scale * 128 // max(w, h)) if max(w, h) > 128 else scale
    img = tex.convert('RGBA').resize((w * scale, h * scale), Image.NEAREST)
    dr = ImageDraw.Draw(img)
    for k, m in enumerate(meshes):
        c = colours[k % len(colours)]
        for tri in m['tris']:
            pts = [(m['uv'][i, 0] * w * scale, (1 - m['uv'][i, 1]) * h * scale) for i in tri]
            dr.polygon(pts, outline=c + (255,))
    return img


if __name__ == '__main__':
    args = sys.argv[1:]
    front = '+z'
    if '--front' in args:
        i = args.index('--front')
        front = args[i + 1]
        del args[i:i + 2]
    zup = 0
    if '--zup' in args:
        i = args.index('--zup')
        zup = int(args[i + 1])
        del args[i:i + 2]
    tex_p, out_dir, *mesh_ps = args
    os.makedirs(out_dir, exist_ok=True)
    tex = Image.open(tex_p)
    meshes = [load(p, zup) for p in mesh_ps]
    for m in meshes:
        print(m['name'], 'verts', len(m['pos']), 'tris', len(m['tris']),
              'pos min', m['pos'].min(0).round(3), 'max', m['pos'].max(0).round(3))
    views(meshes, tex, front=front).save(os.path.join(out_dir, 'views.png'))
    uv_overlay(meshes, tex).save(os.path.join(out_dir, 'uv_overlay.png'))
    print('wrote', os.path.join(out_dir, 'views.png'), 'and uv_overlay.png')
