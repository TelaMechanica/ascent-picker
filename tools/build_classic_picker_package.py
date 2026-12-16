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
OBSERVER_STARTUP = '7259412f0b6379ea79978fe5ce2fdb02071fb74129863b0484091fa7940988ad'
PRIOR_MANIFEST = '7e8a64af122a603e03a784a9c3865ef8c61fbd65145f8af304b47077b9aedc41'
OBSERVER_PINS = {
    'dbe276b3a23d0ce169ec901c55b5301bbc02555a33e00cda05c6d23060264622': '2529ab691edb4a4e2263ec517b26fafc6bfa67c0a858f859ac82f39a312a0c8c',
    PRIOR_MANIFEST: 'e3cf653ec7b2e79124b072eee8d1c40e37580f9bc06038f3d04256b6d24e5347',
    '1ac2f1dd52f7be9313896195ee8105c2686ae45ffefe9ff34cb5a01944ec23b7': '7f11572a2ff9bf8b5d813a22c0ec9e14b6223e6a1d78c8428bc9a699f564940c',
}
DISPLAY_STARTUP = 'ebddfd79c092f60d6b3b823ef7db1ce69f9ad7ef8408fcfbe604c70b42d39786'
DISPLAY_PINS = {
    '98937757b2017602be22f140f3df3b6baf54ec37812436505d7ed4ea4f483373': '38e8e407c6e865db2150a75196c47f4f480b23295ff6391cc775e6e52af2a851',
    'abcdc5cda766206174c1a9a9d30bf2861f21a64a19ae4b6b7b03d54464848c0d': '892ca05206a1d6b421450f64510b31d3633ca84d6b2f1682d9e0f5a5b6fba540',
    '2529ab691edb4a4e2263ec517b26fafc6bfa67c0a858f859ac82f39a312a0c8c': '5e1f4e0f82b109be4743e01a831d953832694bb3fbc75e310e152270759246ba',
    'e3cf653ec7b2e79124b072eee8d1c40e37580f9bc06038f3d04256b6d24e5347': '84c66b1f4619e5714a41d0c2f651b8eebd1cc3c69179e8ab58658c3626ba19e3',
}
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


def observer_workers(stage, lifecycle):
    # Retain the prior worker bytes for repeat builds of earlier releases.
    # The next lifecycle recognizes either complete manifest during migration.
    for old, new in OBSERVER_PINS.items():
        if stage.count(old.encode()) != 1:
            raise ValueError('Unexpected staging verification table')
        stage = stage.replace(old.encode(), new.encode())
    old = PRIOR_MANIFEST
    check = b'digest "$root/payload.sha256" ' + old.encode()
    if lifecycle.count(check) != 1 or OBSERVER_PINS[old].encode() in lifecycle:
        raise ValueError('Unexpected lifecycle verification table')
    lifecycle = lifecycle.replace(check, check + b' || digest "$root/payload.sha256" ' +
                                  OBSERVER_PINS[old].encode())
    return stage, lifecycle


def build(bundle, companions, startup):
    with ZipFile(BytesIO(checked(bundle.read_bytes(), BUNDLE))) as outer:
        with ZipFile(BytesIO(outer.read('variants/classic.zip'))) as variant:
            owner = checked(variant.read('payload/ascent_picker_rt'), OWNER)
    owned = {name: checked((companions / name).read_bytes(), pin) for name, pin in COMPANIONS.items()}
    owned['ascent_picker_rt'] = owner
    worker = 'classic-picker-lifecycle.sh'
    owned[worker] = (RECEIVER / worker).read_bytes()
    stage = 'stage-classic-startup.sh'
    stage_bytes = (RECEIVER / stage).read_bytes()
    data = startup.read_bytes()
    if sha256(data).hexdigest() == DISPLAY_STARTUP:
        stage_bytes, lifecycle = observer_workers(stage_bytes, owned[worker])
        for old, new in DISPLAY_PINS.items():
            if stage_bytes.count(old.encode()) != 1:
                raise ValueError('Unexpected display staging table')
            stage_bytes = stage_bytes.replace(old.encode(), new.encode())
        check = b'digest "$root/payload.sha256" ' + OBSERVER_PINS[PRIOR_MANIFEST].encode()
        if lifecycle.count(check) != 1:
            raise ValueError('Unexpected display lifecycle table')
        owned[worker] = lifecycle.replace(check, check + b' || digest "$root/payload.sha256" ' +
                                         DISPLAY_PINS[OBSERVER_PINS[PRIOR_MANIFEST]].encode())
        change = 'change-classic-startup.sh'
        return {
            'ascent-picker-classic-lifecycle-1.2.12.zip': packed(owned),
            'classic-widget-stage-1.2.12.zip': packed({
                stage: stage_bytes, change: (RECEIVER / 'change-display-startup.sh').read_bytes()}),
            'classic-widget-startup-1.2.12.zip': data,
        }
    if sha256(data).hexdigest() == OBSERVER_STARTUP:
        stage_bytes, owned[worker] = observer_workers(stage_bytes, owned[worker])
        change = 'change-classic-startup.sh'
        return {
            'ascent-picker-classic-lifecycle-1.2.11.zip': packed(owned),
            'classic-widget-stage-1.2.11.zip': packed({stage: stage_bytes, change: (RECEIVER / change).read_bytes()}),
            'classic-widget-startup-1.2.11.zip': data,
        }
    return {KIT: packed(owned), STAGE: packed({stage: stage_bytes}),
            STARTUP: checked(data, STARTUP_DIGEST)}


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
