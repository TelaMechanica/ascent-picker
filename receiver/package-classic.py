"""Package a verified Classic Gnd485 Picker owner for native lifecycle integration."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo

OWNER = 'ascent_picker_rt'
PROFILE = 'native-gnd485-19.2.14'
BENCH_OWNER_SHA256 = '52a7c762d95dc13da22810e6c2b2c745a9d4dc7df02de8d77f38de11541a1ced'

# Shared attachment files are supplied for review, without assigning ownership
# of the vendor hooks, supervisor, or Mapster processes to Picker.
INDUSTRIAL_COMPANIONS = {
    'ascent_picker_overlay': 'cffb0d28d1ca98ef7f3aecccd9d13459551950deef8ffc2fafa157d881931830',
    'ascent_picker_ipc_client': '88972c8684f66cd860fc30bd0f271686e44e1e8b0597df8615cae6eea1c99302',
    'libascent_native_qt_overlay.so': '98937757b2017602be22f140f3df3b6baf54ec37812436505d7ed4ea4f483373',
    'libascent_native_uart_tap.so': '00b050f4e5d3b71423ddc8cb2cb3ef4cd76ce1c039d5eccfed6e7fa6e3ec9381',
}


def package(build_directory, archive, *, industrial_companions=None):
    build = json.loads((build_directory / 'build.json').read_bytes())
    owner = (build_directory / OWNER).read_bytes()
    digest = sha256(owner).hexdigest()
    if (build.get('profile') != PROFILE or build.get('classic_release') is not True
            or build.get('sha256') != digest or digest != BENCH_OWNER_SHA256):
        raise ValueError('Expected the reviewed Classic Picker owner build')
    files = {OWNER: owner}
    if industrial_companions is not None:
        for name, expected in INDUSTRIAL_COMPANIONS.items():
            data = (industrial_companions / name).read_bytes()
            if sha256(data).hexdigest() != expected:
                raise ValueError(f'Classic Industrial companion differs: {name}')
            files[name] = data
    with ZipFile(archive, 'x') as output:
        for name, data in files.items():
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = (0o100644 if name.endswith('.so') else 0o100755) << 16
            output.writestr(entry, data)
    return {
        'profile': PROFILE,
        'requires_native_payload_revision': 16,
        'sha256': sha256(archive.read_bytes()).hexdigest(),
        'files': {name: sha256(data).hexdigest() for name, data in files.items()},
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('build_directory', type=Path)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--industrial-companions', type=Path,
                        help='Include exact Industrial companion files for lifecycle review.')
    args = parser.parse_args()
    receipt = package(args.build_directory, args.archive, industrial_companions=args.industrial_companions)
    print(json.dumps(receipt, indent=2))


if __name__ == '__main__':
    main()
