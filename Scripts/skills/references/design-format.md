# Design file format (paint_skin.py)

A design is a JSON file with an ordered list of **layers**. Each layer picks a
**region** of the body and paints it with a **fill**. Later layers paint over
earlier ones, so go from big areas (shirt, pants) to details (buttons, laces).

```json
{
  "name": "farmer",
  "description": "what the skin looks like, for humans",
  "layers": [
    {"name": "shirt", "region": {...}, "fill": {...}},
    {"note": "buttons", "region": {...}, "fill": {...}}
  ]
}
```

`name` is optional. Give a layer a name when a later layer needs to refer to its
region (`not`, `touching`). `note` is just a label for the log. Add
`"off": true` to skip a layer while you work out which one causes a problem.

## Units

There are two kinds of number, and mixing them up is the easiest mistake:

- **Landmarks are object-space metres.** The values in profile.json `landmarks`
  and the heights in report.txt are positions on the mesh (e.g. `0.94` on a
  1.8 m character). You only edit them in the profile, never in a design.
- **Everything written in a design is a fraction of body height** (1.0 = feet to
  top of head): pattern periods, widths, the offset in `"sleeve_end+0.022"`,
  and plain numbers in `y` (`0.5` = halfway up the body). On a ~1.8 m character
  0.01 ≈ 1.8 cm. paint_skin prints "texels per body height", so
  texels = length × that number.
- **Part-local coordinates**: `py` runs 0 (bottom of the part) → 1 (top).
  `across` runs -1 → +1 across the face (x on front/back/top/bottom faces,
  z on side faces); `across_abs` is its absolute value, so `[0, 0.05]` is a
  thin strip down the middle of each face. Front faces rarely reach `py` 1:
  the top cap of a box usually starts a few percent below, so a band "at the
  very top of the front" is something like `py [0.93, 1]`. Check the texel
  counts in the log.
- **Arms in a T-pose** lie along x, so `y` can't split them into shoulder /
  forearm / hand. Use `across` (along the arm, mirrored between `arm_r` and
  `arm_l`). The arm's `sides` faces are its two end caps, the hand end and the
  shoulder end. `py` runs across the arm's thickness, so `py [0, 0.2]` on its
  front/back faces is the underside strip that faces the body when the arm hangs.

## Region keys (all optional, combined with AND)

| key | meaning |
|---|---|
| `parts` | `["torso", "arm", "leg", "head"]`; `"arm"` matches `arm_l` and `arm_r`, or name one side exactly |
| `faces` / `not_faces` | `front back left right top bottom sides` (left/right are the character's own) |
| `y` | `[low, high]` heights, `null` = open-ended. Low is inclusive, high exclusive |
| `py` | `[low, high]` part-local height |
| `across`, `across_abs` | `[low, high]` part-local width position |
| `y_period` | `{"period": p, "on": w, "from": y, "invert": false}` – horizontal bands of height `w` every `p` starting at `from` (buttons, laces, stripes on one part) |
| `row_period` | `{"period": n, "on": k, "offset": 0, "from": y, "invert": false}` – the same, counted in **texel rows** (per part and face, upwards from the first row at or above `from`). Use it for pixel-exact patterns (braids, chevrons, 1-px stripes): rows are often unevenly spaced on the body, so a `y_period` thinner than ~2 rows drops or doubles rows |
| `mask` | `skin`, `not_skin`, `hair`, `eyes`, `stain`, `all`, or a list of them (AND) – judged on the **original** texture colours |
| `orig` | colour test on the original texel: `{"lum": [lo, hi], "sat": [lo, hi], "hue": [lo, hi], "blue_dominant": true}` (lum 0–255, sat 0–1, hue degrees; hue ranges may wrap, e.g. `[330, 30]`) |
| `not` | list of earlier layer names whose texels are excluded |
| `touching` | an earlier layer name: only texels next to that region (`touch_px` = distance, default 1) |
| `any` | list of sub-regions; the union of them is ANDed with the other keys |

Masks: `skin` = close to the profile's skin colour; `hair` = dark, non-skin
texels on the head that are not eyes; `eyes` = eye whites and black pupils
(protect them when recolouring heads); `stain` = far from the skin colour (use
on bare skin areas to remove dirt, rips and leftover clothing).

## Fill types

| type | keys | use |
|---|---|---|
| `keep` | – | copy the original (belt, face, a logo you like) |
| `solid` | `color`, `noise` (0.07), `coarse` (0.04), `pattern: "twill"`, `twill_dark` (0.9) | flat cloth or leather; twill = denim diagonal |
| `plaid` | `colors` [base, single, crossing], `period` | buffalo/tartan check |
| `check` | `colors` [a, b], `period` | two-colour checkerboard |
| `stripes` | `colors` [a, b, ...], `period`, `direction` (`horizontal`/`vertical`) | sailor shirt, prison stripes, socks |
| `ramp` | `dark`, `light`, `lum_max` (80), `gamma` (1) | recolour keeping the original shading (hair, beard, a leather jacket) |
| `tint` | `mul`, `add` | darken/lighten what is already painted (creases, edges, cuffs) |
| `skin` | `noise`, `coarse`, `color` (optional override) | paint skin (cover rips, make bare arms); uses the median original skin of the same part, so new bare areas match the skin next to them |
| `fade` | `color`, `center` (height), `width`, `strength`, `cutoff` | worn knees, sun-bleached shoulders |

`noise` is per-texel brightness jitter and `coarse` a 2-texel jitter; they keep
flat fills looking hand-painted. Set both to 0 for crisp details (buttons, buckles).

## Common changes

- **Covering skin** (shorts → long pants, V-neck → crew neck): just paint the
  clothing over it. Don't copy a `keep` layer for the neck from the example, or
  the old neckline stays as a skin island. Add a landmark such as
  `"collar"` to the profile if you need a new neckline height.
- **Revealing skin** (long sleeves → short): `skin` fill on the newly bare area,
  plus a `stain`-mask layer on the old bare area to clear rips and leftovers.
  Check accessories (wristbands, tattoos) per side: they are often on one arm
  only, so name `arm_l` / `arm_r` instead of `arm`.
- **Recolouring hair**: `ramp` on the `hair` mask keeps the strand shading.

## Patterns line up across faces

Patterns are computed from the 3D position on each face, so plaid on the front
of the torso continues onto the sides and arms. Periods are in body-height
units; 0.06 gives ~4 checks across a blocky torso.

## Worked example

`lumberjack.json` (in the skill's assets folder) is a complete design: plaid shirt with
rolled sleeves, button placket, collar outline, suspenders with clips, kept
belt, twill jeans with faded knees and cuffs, laced boots, ginger hair.
Copy it and change colours/layers rather than starting from nothing.
