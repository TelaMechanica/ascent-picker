"""Build the Ascent VRX support archives for a unified Picker package.

The receiver bundle supplies the verified owner. The retained native build
supplies two companion executables. Service Mode's common startup package is
verified separately so Mapster can use it without Picker. No host executables
or operator-specific files are obtained from the receiver.
"""

from argparse import ArgumentParser
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

RECEIVER = Path(__file__).resolve().parents[1] / 'receiver'
BUNDLE = '5731ec078c88fbae460a29070f00e18f585c89728ca7b5100c18b9604097fe7a'
KIT = 'ascent-picker-classic-lifecycle-1.2.10.zip'
STAGE = 'classic-widget-stage-1.2.10.zip'
STARTUP = 'classic-widget-startup-1.2.10.zip'
STARTUP_DIGEST = '0d83fda0d79aea8c9468fddee32c495c7cc76eefc56e9a8bd6af84bceda4ff23'
OWNER = '52a7c762d95dc13da22810e6c2b2c745a9d4dc7df02de8d77f38de11541a1ced'
COMPANIONS = {
    'ascent_picker_overlay': 'cffb0d28d1ca98ef7f3aecccd9d13459551950deef8ffc2fafa157d881931830',
    'ascent_picker_ipc_client': '88972c8684f66cd860fc30bd0f271686e44e1e8b0597df8615cae6eea1c99302',
}


def checked(data, pin):
    if sha256(data).hexdigest() != pin:
        raise ValueError('Unrecognized Picker receiver input')
    return data


def packed(members):
    stream = BytesIO()
    with ZipFile(stream, 'w') as output:
        for name, data in sorted(members.items()):
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            output.writestr(entry, data, compress_type=ZIP_DEFLATED)
    return stream.getvalue()


def build(bundle, companions, startup):
    with ZipFile(BytesIO(checked(bundle.read_bytes(), BUNDLE))) as outer:
        with ZipFile(BytesIO(outer.read('variants/classic.zip'))) as variant:
            owner = checked(variant.read('payload/ascent_picker_rt'), OWNER)
    owned = {name: checked((companions / name).read_bytes(), pin) for name, pin in COMPANIONS.items()}
    owned['ascent_picker_rt'] = owner
    worker = 'classic-picker-lifecycle.sh'
    owned[worker] = (RECEIVER / worker).read_bytes()
    stage = 'stage-classic-startup.sh'
    return {KIT: packed(owned), STAGE: packed({stage: (RECEIVER / stage).read_bytes()}),
            STARTUP: checked(startup.read_bytes(), STARTUP_DIGEST)}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for key in ('bundle', 'companions', 'startup', 'output_directory'):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    files = build(args.bundle, args.companions, args.startup)
    args.output_directory.mkdir(exist_ok=False)
    for basename, data in files.items():
        with (args.output_directory / basename).open('xb') as stream:
            stream.write(data)
        print(sha256(data).hexdigest(), basename)
