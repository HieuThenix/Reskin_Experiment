# Finding the texture a character really uses

Work from the scene object the user means, down to the texture, then check code
that might replace it. All of these are plain-text searches when the project
uses Force Text serialization (the default).

## 1. Object → renderer → material → mesh

1. Find the prefab or scene that contains the object (search `m_Name: <Object>`
   in `*.prefab` / `*.unity`). Player characters are often spawned from a prefab
   (`Player(Clone)` in the hierarchy means `Player.prefab`).
2. In that file, the `SkinnedMeshRenderer:` / `MeshRenderer:` blocks list
   `m_Materials:` (material GUIDs) and `m_Mesh:` (mesh GUID).
3. Resolve a GUID to a file by searching the `.meta` files:
   `grep -rl --include=*.meta "guid: <GUID>" Assets`.
   When searching for *references* to a GUID, ignore editor-tool caches (for
   example `FR2_Cache.asset` from Find Reference 2, or anything under a plugin's
   cache/Library folder): they list every asset and are not real references.
4. In the `.mat` file, `m_TexEnvs` lists texture slots. The main one is usually
   `_MainTex` or `_BaseMap`, but custom shaders use their own names (e.g. `_Main`).

Note every mesh involved: body and head are often separate renderers and
meshes, and first-person hands usually have their own mesh and texture.

## 2. Does code replace the texture at runtime?

Search the scripts:

```
grep -rn "SetTexture\|mainTexture\|sharedMaterial\|\.material\b" Assets --include=*.cs
```

Look for components on the character (or a manager) that pick a texture from an
array or list — typical names: `skinTexture`, `skins`, `GetSkinTexture`,
`ShowSkin`, `useSkin`, `CharacterSkin`. If they exist:

- The array is a serialized field on some object. Find where it's filled:
  `grep -rl "skinTexture:" Assets --include=*.unity --include=*.prefab --include=*.asset`.
  Each `- {fileID: 2800000, guid: ...}` line is one skin; the index is the
  skin id the save data uses (id 0 is usually the default skin).
- Changing the material alone will not stick: at runtime the script writes the
  list entry into the material (and with `sharedMaterial` in the editor it
  even overwrites the material asset during Play mode).
- Parallel arrays usually exist for the same skin id: first-person hand
  textures, preview icons for a skin shop. Keep them consistent when adding a
  new skin rather than replacing one.

## 3. Replacing vs adding a skin

- **Replace the default skin:** clone the texture asset, then repoint list
  entry 0 (and the material, so the editor shows it too).
- **Add a new skin:** append to every parallel array (texture, hand texture,
  preview icon) at the same index, and check the shop/unlock code (prices,
  counts hard-coded in scripts, save-data sizes) before promising it will
  appear in game.

## 4. Unity details that bite

- Keep the copied import settings: pixel-art skins need Filter Mode = Point
  and the original max size, or they blur.
- Editing scene/prefab YAML while that scene is open: Unity will offer to
  reload; reloading keeps the edit, saving the open scene overwrites it.
- GUIDs must be unique — always make a new one (clone_texture_asset.py does)
  instead of copying a .meta as-is.
