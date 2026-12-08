"""Add a new texture to a Unity project next to an existing one, with the same import settings.

Copies new_image to <existing folder>/<new_name>, and writes its .meta by copying the
existing texture's .meta with a fresh GUID (so Point filtering, size, compression,
sprite settings etc. all match) and fresh spriteIDs. Works for sprites too (shop icons):
clone the old icon. Prints both GUIDs for swapping references; a single-mode sprite is
referenced as {fileID: 21300000, guid: <new guid>, type: 3}.

usage: clone_texture_asset.py Assets/.../Existing.png new_image.png New_Name.png
"""
import os
import re
import shutil
import sys
import uuid

existing, new_img, new_name = sys.argv[1:4]
meta_src = existing + '.meta'
if not os.path.exists(meta_src):
    sys.exit(f'no .meta next to {existing}; is it inside a Unity project Assets folder?')
dest = os.path.join(os.path.dirname(existing), new_name)
if os.path.exists(dest) or os.path.exists(dest + '.meta'):
    sys.exit(f'{dest} already exists; pick another name or remove it first')

meta = open(meta_src, encoding='utf-8', newline='').read()
old_guid = re.search(r'^guid: ([0-9a-f]{32})', meta, re.M).group(1)
new_guid = uuid.uuid4().hex
shutil.copyfile(new_img, dest)
with open(dest + '.meta', 'w', encoding='utf-8', newline='') as f:
    meta = meta.replace(f'guid: {old_guid}', f'guid: {new_guid}', 1)
    meta = re.sub(r'spriteID: (?!0{32})[0-9a-f]{32}', lambda m: 'spriteID: ' + uuid.uuid4().hex, meta)
    f.write(meta)
print(f'added   {dest}')
print(f'old guid {old_guid}  ({os.path.basename(existing)})')
print(f'new guid {new_guid}  ({new_name})')
