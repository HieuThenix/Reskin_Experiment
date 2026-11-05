"""Restore the smooth background of a recoloured icon from the original.

Flood-fills the original from seed points across pixels whose colour changes
smoothly (small neighbour differences), then copies that region back.

usage: keep_bg.py original recoloured
"""
import sys
import numpy as np
from PIL import Image

TOL = 7.0
orig_p, new_p = sys.argv[1:3]
o = np.asarray(Image.open(orig_p).convert('RGBA'), float)
n = np.asarray(Image.open(new_p).convert('RGBA'), np.uint8).copy()
h, w = o.shape[:2]
rgb = o[..., :3]

# edges where neighbouring pixels are similar enough to belong to one region
dx = np.sqrt(((rgb[:, 1:] - rgb[:, :-1]) ** 2).sum(-1)) < TOL
dy = np.sqrt(((rgb[1:] - rgb[:-1]) ** 2).sum(-1)) < TOL

mask = np.zeros((h, w), bool)
for fy, fx in [(0.12, 0.15), (0.12, 0.85), (0.4, 0.08), (0.4, 0.92), (0.06, 0.5)]:
    mask[int(fy * h), int(fx * w)] = True
# frame seeds: a few pixels in from each edge
for y, x in [(4, w // 2), (h - 5, w // 2), (h // 2, 4), (h // 2, w - 5),
             (7, w // 3), (h - 8, w // 3), (7, 2 * w // 3), (h - 8, 2 * w // 3)]:
    mask[y, x] = True
mask &= o[..., 3] > 200
# keep partially transparent rim pixels (outer anti-aliasing) original too
mask |= (o[..., 3] < 250) & (o[..., 3] > 0)

while True:
    grow = mask.copy()
    grow[:, 1:] |= mask[:, :-1] & dx
    grow[:, :-1] |= mask[:, 1:] & dx
    grow[1:] |= mask[:-1] & dy
    grow[:-1] |= mask[1:] & dy
    if (grow == mask).all():
        break
    mask = grow

n[mask] = o[mask].astype(np.uint8)
Image.fromarray(n, 'RGBA').save(new_p)
print(new_p.split('/')[-1], 'background pixels restored:', int(mask.sum()), 'of', h * w)
