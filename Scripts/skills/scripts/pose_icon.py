"""Render a shop/preview icon of a reskinned character: arms lowered from the T-pose,
a three-quarter view, slight downward camera tilt, transparent background.
Optionally fit it into an existing icon's canvas (same size, framing and padding).

usage: pose_icon.py profile.json texture.png out.png [--like old_icon.png] [--scale 2]
                    [--yaw -22] [--pitch 10] [--arm 90] [--size 1400]

  profile.json  from analyze_body.py (meshes, parts and zup are read from it)
  --like        existing icon to match: output gets its canvas size x --scale, the character
                its bounding-box height, bottom edge and horizontal centre
  --yaw         degrees; negative turns the character's right side towards the viewer
  --pitch       degrees the camera looks down (girl 10, boy 14 in the first project)
  --arm         degrees to rotate the arms down about the shoulder (90 = straight down)

Arms are rotated about a pivot one half arm-thickness in from the shoulder end, then
shifted so their top lines up with the top of the torso: otherwise they float above the
shoulders and look oversized and detached. If the old icon shows sprite pixels at a
coarser grid, render at --size 1400 and let the fit downscale (LANCZOS).
"""
import json
import math
import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import texel_map as tm   # noqa: E402
import unity_mesh as um  # noqa: E402


def pose(profile, arm_deg):
    meshes = []
    for mi, path in enumerate(profile['meshes']):
        m = um.load(path, profile.get('zup', 0))
        isl = tm.uv_islands(m)

        def verts(part):
            ids = [d['island'] for d in profile['islands'] if d['mesh'] == mi and d['part'] == part]
            return np.unique(m['tris'][np.isin(isl, ids)])

        tv = verts('torso')
        ttop = m['pos'][tv][:, 1].max() if len(tv) else None
        for side in ('arm_l', 'arm_r'):
            v = verts(side)
            if not len(v):
                continue
            P = m['pos'][v].copy()
            s = np.sign(P[:, 0].mean())
            x, y = P[:, 0] * s, P[:, 1]
            yl, yh = y.min(), y.max()
            px, py = x.min() + (yh - yl) / 2, (yh + yl) / 2
            a = math.radians(arm_deg)
            dx, dy = x - px, y - py
            nx = px + dx * math.cos(a) + dy * math.sin(a)
            ny = py - dx * math.sin(a) + dy * math.cos(a)
            if ttop is not None:
                ny += ttop - ny.max()
            m['pos'][v, 0] = nx * s
            m['pos'][v, 1] = ny
        meshes.append(m)
    return meshes


def turn(meshes, yaw, pitch):
    b, a = math.radians(yaw), math.radians(pitch)
    Ry = np.array([[math.cos(b), 0, -math.sin(b)], [0, 1, 0], [math.sin(b), 0, math.cos(b)]], np.float32)
    Rx = np.array([[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]], np.float32)
    for m in meshes:
        m['pos'] = (m['pos'] @ Ry.T) @ Rx.T


def fit(raw, like, scale):
    old = Image.open(like).convert('RGBA')
    ow, oh = old.size
    ob = old.getchannel('A').point(lambda v: 255 if v > 40 else 0).getbbox()
    raw = raw.crop(raw.getbbox())
    th = (ob[3] - ob[1]) * scale
    tw = round(raw.width * th / raw.height)
    if tw > ow * scale:
        tw = ow * scale
        th = round(raw.height * tw / raw.width)
    ch = raw.resize((tw, th), Image.LANCZOS)
    can = Image.new('RGBA', (ow * scale, oh * scale), (0, 0, 0, 0))
    cx = (ob[0] + ob[2]) / 2 * scale
    x = int(round(min(max(cx - tw / 2, 0), ow * scale - tw)))
    can.alpha_composite(ch, (x, ob[3] * scale - th))
    return can


def main(argv):
    opts = {'--yaw': '-22', '--pitch': '10', '--arm': '90', '--size': '1400', '--scale': '2', '--like': None}
    for k in list(opts):
        if k in argv:
            i = argv.index(k)
            opts[k] = argv[i + 1]
            del argv[i:i + 2]
    prof_p, tex_p, out_p = argv
    profile = json.load(open(prof_p, encoding='utf-8'))
    meshes = pose(profile, float(opts['--arm']))
    turn(meshes, float(opts['--yaw']) + (180 if profile.get('front', '+z') == '-z' else 0), float(opts['--pitch']))
    img = um.render(meshes, Image.open(um.resolve(tex_p)), yaw=0, size=int(opts['--size']),
                    light=(-0.45, 0.55, 0.75))
    if opts['--like']:
        img = fit(img, um.resolve(opts['--like']), int(opts['--scale']))
    else:
        img = img.crop(img.getbbox())
    os.makedirs(os.path.dirname(os.path.abspath(out_p)), exist_ok=True)
    img.save(out_p)
    print('saved', out_p, img.size)


if __name__ == '__main__':
    main(sys.argv[1:])
