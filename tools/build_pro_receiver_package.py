"""Build the VRX Pro unified widget receiver qualification archive.

Mirrors ascent-mapster/tools/build_max_receiver_package.py. The Pro ships picker
and mapster as one /opt/ascent bundle plus a picker tree under
/usrdata/ascent/widgets/picker, installed by receiver/install-pro.sh. Every input
is pinned to the proven, bench-captured build (the digests the recognize layer
and pro_profile.py already trust); the build fails if any input byte changed.

Usage: build_pro_receiver_package.py <source-dir> <installer> <output.zip>
  <source-dir>  holds the payload members named in SOURCES (flat).
  <installer>   receiver/install-pro.sh.
Prints the output archive sha256 (pin it as _PRO_RECEIVER_ARCHIVE_DIGEST).
"""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo


# member-name -> expected sha256 (the proven Pro build).
SOURCES = {
    'ascent-start.sh': 'ebf36e97c09b1ac0ef8aff57b25b4adea03b33b2a5baec81686da87cfe89535c',
    'ascent_map_engine': '1c3feb0d3549928e8f5e47b29665b09fc136354da9081cb245d4c7798081ac4d',
    'ascent_picker_overlay': 'cb0c85988aebbcf928559536bfab8c9bfac0022185d8f7efc9c375bce4731e0c',
    'ascent_runtime_bridge': '067433ea4599bb8f2c3482daf94a426aea4092a01370b5ea2a2eefc58314a9c8',
    'libascent_frame_overlay.so': 'b9a0ee64bd7213f94b9f366a2754a0c184fee8e1704d4930fa7e931931306128',
    'ascent_picker_rt': '933463555123d5f2aab3c30ef39b193f3c6a4a4f5652535ad6ea3fd1626248fe',
    'picker_ascent_picker_overlay': 'cb0c85988aebbcf928559536bfab8c9bfac0022185d8f7efc9c375bce4731e0c',
    'libascent_uart_mirror_tap.so': '35b27ea25dc1189bedacfcf15b4193103092bec0cb66421b2e0b3c62e9b5b4b7',
    'picker_libascent_frame_overlay.so': 'b9a0ee64bd7213f94b9f366a2754a0c184fee8e1704d4930fa7e931931306128',
    'picker-start.sh': 'fbf70405e99adfd19f5d56aa8a49ddac481de443afc8099b0b9b2636eceb646a',
    'S99zascent': '8ce5712663ea3f239bbe6345eaef967f237e6a66434f34affcfaf7e7ad4f2a49',
    'S99zascentpicker': 'fbf70405e99adfd19f5d56aa8a49ddac481de443afc8099b0b9b2636eceb646a',
}


def build(source, installer, output):
    payload = {}
    inventory = {}
    for name, expected in SOURCES.items():
        data = (source / name).read_bytes()
        if sha256(data).hexdigest() != expected:
            raise ValueError(f'VRX Pro input changed: {name}')
        member = f'payload/{name}'
        payload[member] = data
        inventory[member] = expected
    installer_bytes = installer.read_bytes()
    payload['receiver/install-pro.sh'] = installer_bytes
    manifest = {
        'schema': 'ascent.pro.receiver-qualification.v1',
        'id': 'pro-widgets',
        'receiver_profile': 'pro-18.21.10',
        'engine_version': '1.0.0',
        'installer_sha256': sha256(installer_bytes).hexdigest(),
        'files': inventory,
    }
    payload['receiver-package.json'] = (json.dumps(manifest, sort_keys=True) + '\n').encode()
    with ZipFile(output, 'x') as archive:
        for name, data in sorted(payload.items()):
            member = ZipInfo(name)
            member.create_system = 3
            text = name in ('receiver-package.json',)
            mode = 0o100644 if text else 0o100755
            member.external_attr = mode << 16
            archive.writestr(member, data)
    return sha256(output.read_bytes()).hexdigest()


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Directory holding the SOURCES members')
    parser.add_argument('installer', type=Path, help='receiver/install-pro.sh')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(build(args.source, args.installer, args.output))
