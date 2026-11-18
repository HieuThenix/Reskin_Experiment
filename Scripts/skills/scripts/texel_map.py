"""Map every texel of a texture back to the 3D surface point it paints.

texel_map(meshes, size) -> dict of per-texel arrays (H, W):
  hit   bool   texel is covered by some triangle
  pos   (3,)   interpolated object-space position
  nrm   (3,)   outward face normal (unit)
  mesh  int    index into meshes (-1 = none)
  isl   int    UV island id within that mesh (-1 = none)
Islands are found by joining triangles that share UV coordinates.
"""
import numpy as np
from unity_mesh import outward
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components


def uv_islands(m):
    _, wid = np.unique(np.round(m['uv'], 4), axis=0, return_inverse=True)
    wt = wid.ravel()[m['tris']]
    n = wt.max() + 1
    r = np.concatenate([wt[:, 0], wt[:, 1]])
    c = np.concatenate([wt[:, 1], wt[:, 2]])
    _, lab = connected_components(coo_matrix((np.ones(len(r)), (r, c)), shape=(n, n)), directed=False)
    return lab[wt[:, 0]]


def texel_map(meshes, size):
    w, h = size
    out = dict(hit=np.zeros((h, w), bool), pos=np.zeros((h, w, 3), np.float32),
               nrm=np.zeros((h, w, 3), np.float32), mesh=np.full((h, w), -1),
               isl=np.full((h, w), -1))
    for mi, m in enumerate(meshes):
        isl = uv_islands(m)
        normals = outward(m)
        for ti, tri in enumerate(m['tris']):
            P = m['pos'][tri]
            n = normals[ti]
            if not n.any():
                continue
            x = m['uv'][tri, 0] * w
            y = (1 - m['uv'][tri, 1]) * h
            d = (y[1] - y[2]) * (x[0] - x[2]) + (x[2] - x[1]) * (y[0] - y[2])
            if abs(d) < 1e-9:
                continue
            x0, x1 = max(0, int(np.floor(x.min()))), min(w - 1, int(np.ceil(x.max())))
            y0, y1 = max(0, int(np.floor(y.min()))), min(h - 1, int(np.ceil(y.max())))
            gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
            w0 = ((y[1] - y[2]) * (gx - x[2]) + (x[2] - x[1]) * (gy - y[2])) / d
            w1 = ((y[2] - y[0]) * (gx - x[2]) + (x[0] - x[2]) * (gy - y[2])) / d
            w2 = 1 - w0 - w1
            ins = (w0 >= -0.02) & (w1 >= -0.02) & (w2 >= -0.02)
            if not ins.any():
                continue
            yy, xx = np.nonzero(ins)
            yy += y0
            xx += x0
            W = np.stack([w0[ins], w1[ins], w2[ins]], -1)
            out['pos'][yy, xx] = W @ P
            out['nrm'][yy, xx] = n
            out['hit'][yy, xx] = True
            out['mesh'][yy, xx] = mi
            out['isl'][yy, xx] = isl[ti]
    return out
