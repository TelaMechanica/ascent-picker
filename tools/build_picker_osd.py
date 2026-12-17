"""Extend the reviewed display startup with a matched live Picker binary pair."""
import argparse
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile
import io
import json
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_classic_picker_package import checked, packed, DISPLAY_STARTUP, RECEIVER, COMPANIONS

def build(root, libc):
    lifecycle = checked((root/'ascent-picker-classic-lifecycle-1.2.12.zip').read_bytes(),
                        '108d1973435a45d80b6bb4f960ccc4976771d61aa4c8c09054dfb68f14c64ea5')
    startup = checked((root/'classic-widget-startup-1.2.12.zip').read_bytes(), DISPLAY_STARTUP)
    native = root/'picker-native'
    subprocess.run([sys.executable, '-IB', RECEIVER/'build-classic.py', '--libc', libc,
                    '--output', native], check=True, stdout=subprocess.DEVNULL)
    with ZipFile(io.BytesIO(lifecycle)) as z:
        ipc = 'ascent_picker_ipc_client'
        files = {ipc:checked(z.read(ipc), COMPANIONS[ipc])}
    for name, pin in {
        'ascent_picker_rt':'3701136b25f2a0c0fe997d4c43f7e9416f8a958042c51696398bd806b016b50c',
        'ascent_picker_overlay':'37865b2eb3b5b5c327d087d270889c25370dc4807a8af899cb2c9f2e57f5dfa5',
    }.items():
        files[name] = checked((native/name).read_bytes(), pin)
    files['classic-picker-lifecycle.sh'] = (RECEIVER/'picker-osd-lifecycle.sh').read_bytes()
    with ZipFile(io.BytesIO(startup)) as z:
        host = {n:z.read(n) for n in z.namelist() if n not in ('manifest.json','payload.sha256')}
    host['native-start.sh'] = (RECEIVER/'picker-native-start.sh').read_bytes()
    pins = {name:sha256(data).hexdigest() for name,data in sorted(host.items())}
    manifest = dict(files=pins, schema='ascent.widgets.classic-startup.v1')
    host['manifest.json'] = (json.dumps(manifest,indent=2,sort_keys=True)+'\n').encode()
    host['payload.sha256'] = ''.join(f'{v}  {n}\n' for n,v in pins.items()).encode()
    checked(host['payload.sha256'],'71baf3022c331b48b9c3cb79cd408b8c0f40d576ade8f97a03f435c3e40a6df8')
    for name, entries in {
        'ascent-picker-classic-lifecycle-1.2.19.zip':files,
        'picker-supervisor-1.2.19.zip':host,
        'picker-transition-1.2.19.zip':{'change-classic-startup.sh':(RECEIVER/'change-picker-startup.sh').read_bytes()},
    }.items():
        with (root/name).open('xb') as out:
            out.write(packed(entries))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('libc',type=Path)
    args=parser.parse_args()
    build(args.root,args.libc)
