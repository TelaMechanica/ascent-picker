"""Build an independent Picker bench bundle.

Members are the host backend (host/), the widget UI (widget/), the receiver
runtime and packaging (receiver/), and the documentation (docs/), plus the
host-side projection twins they depend on. The archive is deterministic: a stable
member order, fixed Zip metadata, and a manifest carrying a sha256 per file.

Two source modes:
  * default -- read each member from a committed Git revision (for the repo), and
  * --source-tree -- read from the working tree (pre-commit, and for a build dir
    that is not a Git repository).
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
MEMBER_DIRS = ('host', 'widget', 'receiver', 'docs')
# Host-side projection twins the backend imports; they live at the repo root
# (shared with the native-subset inventory and the projection contract test).
EXTRA_FILES = ('cells_projection.py', 'picker_projection.py')
# Never bundle caches or build detritus.
SKIP_SUFFIXES = ('.pyc', '.pyo')
SKIP_PARTS = ('__pycache__',)


def _keep(name: str) -> bool:
    parts = name.split('/')
    if any(part in SKIP_PARTS for part in parts):
        return False
    return not name.endswith(SKIP_SUFFIXES)


def git(*args):
    return subprocess.check_output(('git', '-C', str(ROOT), *args))


def _git_members(revision):
    commit = git('rev-parse', '--verify', '--end-of-options',
                 revision + '^{commit}').decode().strip()
    listed = git('ls-tree', '-r', '--name-only', '-z', commit).decode().split('\0')
    names = [n for n in listed if n and (n.split('/', 1)[0] in MEMBER_DIRS or n in EXTRA_FILES)]
    names = sorted(n for n in names if _keep(n))
    payload = {name: git('show', f'{commit}:{name}') for name in names}
    return commit, payload


def _tree_members():
    names = set()
    for directory in MEMBER_DIRS:
        base = ROOT / directory
        if not base.is_dir():
            continue
        for path in base.rglob('*'):
            if path.is_file():
                names.add(path.relative_to(ROOT).as_posix())
    for extra in EXTRA_FILES:
        if (ROOT / extra).is_file():
            names.add(extra)
    names = sorted(n for n in names if _keep(n))
    payload = {name: (ROOT / name).read_bytes() for name in names}
    return 'working-tree', payload


def build(output, *, revision='HEAD', source_tree=False):
    source, payload = _tree_members() if source_tree else _git_members(revision)
    manifest = {
        'id': 'picker',
        'schema': 'ascent.picker.bench-bundle.v1',
        'source': source,
        'files': {name: sha256(blob).hexdigest() for name, blob in payload.items()},
    }
    with ZipFile(output, 'x', compression=ZIP_DEFLATED) as archive:
        members = (*payload.items(),
                   ('picker-bundle.json', json.dumps(manifest, indent=2, sort_keys=True).encode() + b'\n'))
        for name, blob in members:
            entry = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, blob, compress_type=ZIP_DEFLATED)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--revision', default='HEAD')
    parser.add_argument('--source-tree', action='store_true',
                        help='Read members from the working tree instead of Git')
    options = parser.parse_args()
    build(options.output, revision=options.revision, source_tree=options.source_tree)
