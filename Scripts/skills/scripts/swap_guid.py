"""Point a reference in a Unity YAML file (scene, prefab, material, asset) at another asset.

Replaces `guid: OLD` with `guid: NEW`, keeping line endings. By default it changes
every occurrence; with --after KEY it changes only the first occurrence that follows
a line containing KEY (e.g. one entry of a skin list), and with --count N only N.
Prints each changed line with its line number. Use --dry-run to only show them.

usage: swap_guid.py FILE OLD_GUID NEW_GUID [--after "  skinTexture:"] [--count N] [--dry-run]
"""
import sys

args = sys.argv[1:]
opts = {'--after': None, '--count': None}
dry = '--dry-run' in args
if dry:
    args.remove('--dry-run')
for k in list(opts):
    if k in args:
        i = args.index(k)
        opts[k] = args[i + 1]
        del args[i:i + 2]
path, old, new = args
text = open(path, encoding='utf-8', newline='').read()
lines = text.splitlines(keepends=True)
limit = int(opts['--count']) if opts['--count'] else (1 if opts['--after'] else None)
armed = opts['--after'] is None
changed = 0
for i, line in enumerate(lines):
    if not armed and opts['--after'] in line:
        armed = True
        continue
    if armed and f'guid: {old}' in line:
        lines[i] = line.replace(f'guid: {old}', f'guid: {new}')
        changed += 1
        print(f'{path}:{i + 1}: {lines[i].rstrip()}')
        if limit and changed >= limit:
            break
if not changed:
    sys.exit('no matching reference found (check the GUID and --after key)')
if not dry:
    open(path, 'w', encoding='utf-8', newline='').write(''.join(lines))
print(('would change' if dry else 'changed'), changed, 'reference(s)')
