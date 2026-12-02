"""Build the combined Picker 1.2.9 package from the reviewed host and Classic assets."""
from argparse import ArgumentParser
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

BASE = '8b870817ab600907624e73216523699ba2a9d9ab06e4cab085731d17f67893dc'
COMPANIONS = '6aba733fdecbb7b66edd0d0238f54b0783f17f87b6d19b8b927c99b5441f042e'
WORKER = 'classic-picker-lifecycle.sh'
KIT = 'ascent-picker-classic-lifecycle-1.2.9.zip'
STARTUP = 'classic-widget-startup.zip'
STARTUP_DIGEST = 'e33b89381a76d9b51512477cc862fa8160bb230c3cc71541bce07dd5cbc8fcd9'


def reviewed_zip(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f'Unexpected input archive: {path.name}')
    return ZipFile(BytesIO(data))


def write_members(archive, contents):
    for name, value in sorted(contents.items()):
        entry = ZipInfo(name)
        entry.create_system = 3
        entry.external_attr = 0o100644 << 16
        archive.writestr(entry, value, compress_type=ZIP_DEFLATED)


def build(base, companions, startup, output):
    with reviewed_zip(base, BASE) as archive:
        contents = {name: archive.read(name) for name in archive.namelist()}
    with reviewed_zip(companions, COMPANIONS) as archive:
        owned = {name: archive.read(name) for name in
                 ('ascent_picker_rt', 'ascent_picker_overlay', 'ascent_picker_ipc_client')}
    owned[WORKER] = (Path(__file__).resolve().parents[1] / 'receiver' / WORKER).read_bytes()
    kit = BytesIO()
    with ZipFile(kit, 'w') as archive:
        write_members(archive, owned)
    contents[KIT] = kit.getvalue()
    startup_bytes = startup.read_bytes()
    if sha256(startup_bytes).hexdigest() != STARTUP_DIGEST:
        raise ValueError('Unexpected Classic startup archive')
    contents[STARTUP] = startup_bytes
    staging_script = Path(__file__).resolve().parents[1] / 'receiver' / 'stage-classic-startup.sh'
    stage_archive = BytesIO()
    with ZipFile(stage_archive, 'w') as archive:
        write_members(archive, {staging_script.name: staging_script.read_bytes()})
    contents['classic-widget-stage-1.2.9.zip'] = stage_archive.getvalue()
    manifest = json.loads(contents['widget-package.json'])
    manifest['version'] = '1.2.9'
    contents['widget-package.json'] = json.dumps(manifest, sort_keys=True).encode()
    with ZipFile(output, 'x') as archive:
        write_members(archive, contents)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for argument in ('base', 'companions', 'startup', 'output'):
        parser.add_argument(argument, type=Path)
    args = parser.parse_args()
    build(args.base, args.companions, args.startup, args.output)
