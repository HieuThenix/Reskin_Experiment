---
name: unity-character-reskin
description: Reskin a Unity character's texture (new clothes, hair, beard, boots, colours, patterns) while keeping its UV layout, by tracing every texel back to the 3D body and painting by body region; then install the new skin in the Unity project. Use whenever the user wants a new outfit, skin, costume or colour variant for a player/NPC model, wants to change what a character wears, asks where a character's texture lives or why a texture swap doesn't show up in-game, or wants to preview a texture on a mesh — even if they only say "make him a farmer" or "change the clothes". Works on blocky/voxel and low-poly characters whose meshes are text-serialized Unity .asset files.
---

# Unity character reskin

A character texture is usually a UV atlas: shirt, pants, head and arms cut into
pieces that the mesh wraps around itself. Painting it by looking at the image
(or asking an image AI) scrambles the result on the model. This skill instead
maps every texel to the point on the body it covers, so a design can say
"plaid above the belt, denim below, boots under the knee" and it lands right on
the model, whatever the layout.

Scripts live in `scripts/` next to this file. They need Python 3 with numpy,
scipy and Pillow (`pip install numpy scipy pillow` if an import fails).
Run them by their full path from any working directory (Python finds the
sibling modules they import); the Unity project root is convenient because the
step 5 commands use project-relative `Assets/...` paths. Below, `S` stands for
this skill's `scripts` folder.

Keep working files out of the user's Unity project: use a scratch or experiment
folder for profiles, previews and drafts, and only copy the final texture in.

## 1. Find the texture that is actually used

Find the character's renderer → material → texture, **then check whether code
replaces the texture at runtime**. Skin systems often keep a texture list in a
manager object and call `SetTexture` / `mainTexture` on the shared material, so
editing the material alone appears to work in the editor and silently reverts
in Play mode. `references/finding-the-texture.md` has the search steps and the
grep patterns. Also note which mesh assets the renderers use (body and head can
be separate meshes) — you need them for step 2.

## 2. Analyse the body

```bash
python S/analyze_body.py Original.png WORK/profile Body.asset [Head.asset ...]
```

It writes `profile.json`, `report.txt`, `views.png` (front / right side / back
render of the current skin), `uv_overlay.png` and `parts.png`. Look at the
images before going on:

- **views.png** must show the face in the front view. If you see the back of the
  head, rerun with `--front -z`.
- **parts.png** colours each UV island by its part (head, torso, arm_l/r,
  leg_l/r). If an island is mislabelled, fix its `"part"` in profile.json.
- **landmarks** in profile.json (neckline, shirt_bottom, belt_bottom, sleeve_end,
  knee, boot_top, sole) are object-space heights in metres that start as
  proportional guesses. Correct them using report.txt (same units; rerun with
  `--bins 64` or so for texel-exact hems), which lists the mean colour per height band of each part's front
  and the heights where the colour jumps (shirt → belt → pants → skin → shoes).
  These heights are where the new clothes will start and stop, so getting them
  right is what makes the result look designed rather than stamped on. Add your
  own landmarks (e.g. `"wristband_top"`) if a design needs them.

If `load` fails, the mesh is probably an FBX, binary or compressed asset; see
"Limits" below.

## 3. Write a design

A design is a JSON list of layers (region + fill), painted in order. Read
`references/design-format.md` for every option, and start from
`assets/lumberjack.json` — a complete outfit with plaid shirt, rolled sleeves,
buttons, suspenders, kept belt, jeans with faded knees and cuffs, laced boots
and recoloured hair. Copying it and changing colours and layers is much faster
than writing from nothing.

Design advice that matters on low-res textures:
- Keep what defines the character unless asked otherwise: face, eyes (the
  `eyes` mask), skin tone, distinctive accessories. Use `keep` layers for them.
- When clothing gets longer than the original (shorts → jeans), it simply covers
  the skin. When it gets shorter (long sleeves → rolled), paint the newly bare
  area with `skin` and also clear leftover rips/stains (`stain` mask, or
  `blue_dominant` etc. for leftover cloth colour), or the old clothing ghosts through.
- One texel is a few centimetres. Details narrower than ~1.5 texels (thin
  stripes, small logos) turn into noise, so keep periods ≥ ~4 texels.
- Recolour hair/beard with `ramp` so the original strand shading survives;
  a flat fill makes hair look like a helmet.

## 4. Paint and look

```bash
python S/paint_skin.py WORK/profile/profile.json design.json WORK/out/New.png --preview WORK/out/preview
```

The log lists texels per layer; a `WARNING ... region is empty` almost always
means a wrong landmark, part name or face name. Open `preview/compare.png`
(old skin above new, front / side / back) and check it the way a player
would see it: clothing edges at sensible heights, plaid continuing across seams,
eyes intact, no leftover rips, nothing painted on the wrong part. Iterate on the
design until it looks right (`"off": true` on a layer skips it), then show
the user the preview.

## 5. Install in Unity

Add the texture next to the original with identical import settings (Point
filter, size, compression come from the copied .meta):

```bash
python S/clone_texture_asset.py Assets/Textures/Original.png WORK/out/New.png New_Name.png
```

Then point the reference that is really used at the new GUID — the runtime
skin list entry if there is one, otherwise the material:

```bash
python S/swap_guid.py Assets/Scenes/Game.unity OLD_GUID NEW_GUID --after "  skinTexture:" --dry-run
```

Drop `--dry-run` once the printed line is the one you meant. Repoint the
material too, so the editor shows the new skin outside Play mode. If the skin
system has parallel arrays (first-person hand textures, shop preview icons),
say which ones still show the old look; the hand texture often needs no change
when it is bare skin. Prefer adding a new
texture and repointing over overwriting the original: the user keeps the old
skin and can switch back by reverting one line. Tell the user to let Unity
reimport, and if the edited scene is open in the editor, to choose **Reload**
rather than saving over it. Don't commit unless asked.

## Other tools here

- `scripts/unity_mesh.py TEX OUT mesh.asset ...` — just render a texture on the
  model (front/side/back + UV overlay). Handy for checking any texture, e.g.
  one the user painted by hand.
- `scripts/fit_to_original.py original.png generated.png OUT` — for preview
  icons made with an image AI: removes the white background and fits the
  character into the original icon's canvas and bounds.

## Limits

- Meshes must be **text-serialized** Unity `.asset` files, uncompressed
  (Mesh Compression Off). FBX/OBJ meshes need a different loader (e.g. the
  `trimesh` library) or must be saved out of Unity as an asset first.
- Part detection assumes a humanoid standing upright (Y up). Animals,
  vehicles or props need hand-labelled parts in profile.json.
- All submeshes are painted from the one texture; material tiling/offset is ignored.
- The renderer is pure Python: fine for a few thousand triangles, slow for high-poly models.
