"""Make an AI-generated character render match the original's canvas.

Removes the white background (only white connected to the image border, so
white eye highlights stay), crops to the character, and resizes it into the
same canvas size and character bounds as the original transparent PNG.

Writes two versions:
  <name>_fit.png     character stretched to the original's exact bounds
  <name>_aspect.png  character keeps its own proportions, feet aligned

usage: fit_to_original.py original.png generated.(png|webp|jpg) out_dir
"""
import os
import sys
import numpy as np
from PIL import Image
from scipy import ndimage

BG_TOL = 28      # max distance from pure white still treated as background
FRINGE_PX = 2    # edge band where alpha is estimated from whiteness

orig_p, gen_p, out_dir = sys.argv[1:4]
os.makedirs(out_dir, exist_ok=True)
name = os.path.splitext(os.path.basename(gen_p))[0]

orig = Image.open(orig_p).convert('RGBA')
ow, oh = orig.size
obox = orig.getchannel('A').getbbox()            # character bounds in original
bw, bh = obox[2] - obox[0], obox[3] - obox[1]

rgb = np.asarray(Image.open(gen_p).convert('RGB'), float)
dist = (255 - rgb).max(-1)                         # 0 = pure white

# background = near-white regions that touch the border
cand = dist < BG_TOL
lab, _ = ndimage.label(cand)
edge_labels = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
bg = np.isin(lab, edge_labels[edge_labels > 0])

alpha = np.where(bg, 0.0, 1.0)
# soften the rim: pixels just inside the edge get alpha from how white they are
near_bg = ndimage.binary_dilation(bg, iterations=FRINGE_PX) & ~bg
a_est = np.clip(dist / 90.0, 0.0, 1.0)
alpha[near_bg] = np.maximum(a_est[near_bg], 0.15)
# un-blend white out of rim colours
a3 = alpha[..., None]
safe = np.maximum(a3, 1e-3)
rgb_out = np.where(a3 < 1, (rgb - (1 - a3) * 255) / safe, rgb).clip(0, 255)

rgba = np.dstack([rgb_out, alpha * 255]).astype(np.uint8)
cut = Image.fromarray(rgba, 'RGBA')
cut = cut.crop(cut.getchannel('A').getbbox())
cw, ch = cut.size


def resized(img, size):
    # resize in premultiplied alpha so edges don't pick up dark/white halos
    return img.convert('RGBa').resize(size, Image.LANCZOS).convert('RGBA')


# 1) exact fit to original character bounds
fit = Image.new('RGBA', (ow, oh), (0, 0, 0, 0))
fit.paste(resized(cut, (bw, bh)), obox[:2])
fit.save(os.path.join(out_dir, f'{name}_fit.png'))

# 2) keep proportions, fit inside bounds, centred horizontally, feet on bottom
s = min(bw / cw, bh / ch)
sw, sh = round(cw * s), round(ch * s)
asp = Image.new('RGBA', (ow, oh), (0, 0, 0, 0))
asp.paste(resized(cut, (sw, sh)), (obox[0] + (bw - sw) // 2, obox[3] - sh))
asp.save(os.path.join(out_dir, f'{name}_aspect.png'))

# side-by-side preview on a checkerboard: original | fit | aspect
gap = 20
board = Image.new('RGBA', (ow * 3 + gap * 2, oh), (255, 255, 255, 255))
cb = np.indices((oh, board.width)).sum(0) // 1
tile = ((np.indices((oh, board.width)) // 16).sum(0) % 2) * 40 + 190
board = Image.fromarray(np.dstack([tile] * 3 + [np.full_like(tile, 255)]).astype(np.uint8), 'RGBA')
for i, im in enumerate([orig, fit, asp]):
    board.alpha_composite(im, (i * (ow + gap), 0))
board.convert('RGB').save(os.path.join(out_dir, f'{name}_compare.png'))

print(f'original {ow}x{oh}, character box {obox}')
print(f'generated {cw}x{ch} after cut -> fit {bw}x{bh}, aspect {sw}x{sh} (scale {s:.3f})')
