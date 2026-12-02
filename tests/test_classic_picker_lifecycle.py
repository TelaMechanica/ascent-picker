"""Exercise the Classic Picker worker on a local synthetic receiver filesystem."""

from hashlib import sha256
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import unittest


class ClassicPickerLifecycle(unittest.TestCase):
    def test_picker_owns_only_its_dependencies(self):
        with TemporaryDirectory() as folder:
            exercise_lifecycle(Path(folder))


def exercise_lifecycle(tmp_path):
    source = Path(__file__).resolve().parents[1] / 'receiver' / 'classic-picker-lifecycle.sh'
    root = tmp_path / 'native-widgets-v1'
    state = tmp_path / 'widget_state'
    stage = tmp_path / '.picker-classic-staged'
    for directory in (root, state, stage):
        directory.mkdir()

    payloads = {
        'native-start.sh': b'reviewed supervisor fixture',
        'ascent_picker_rt': b'owner fixture',
        'ascent_picker_overlay': b'overlay fixture',
        'ascent_picker_ipc_client': b'IPC fixture',
    }
    script = source.read_text()
    script = script.replace('/usrdata/ascent/', str(tmp_path) + '/')
    script = script.replace('/tmp/ascent-native-supervisor', str(tmp_path / 'supervisor'))
    pins = re.findall(r'[a-f0-9]{64}', script)
    # Use the coexisting-layout supervisor in this fixture. The next two pins
    # describe the common startup package.
    pins = [pins[0], *pins[3:]]
    assert len(pins) == len(payloads)
    for (name, data), pin in zip(payloads.items(), pins):
        (root if name == 'native-start.sh' else stage).joinpath(name).write_bytes(data)
        script = script.replace(pin, sha256(data).hexdigest())
    candidate = tmp_path / 'candidate.sh'
    candidate.write_text(script)

    mapster_files = {'ascent_map_engine': b'map', 'ascent_runtime_bridge': b'bridge',
                     'libascent_native_qt_overlay.so': b'shared overlay',
                     'libascent_native_uart_tap.so': b'shared UART'}
    for name, data in mapster_files.items():
        (root / name).write_bytes(data)
    checksums = root / 'payload.sha256'
    checksums.write_text(''.join(f'{sha256(data).hexdigest()}  {name}\n' for name, data in mapster_files.items()))
    marker = state / 'picker.enabled'

    def run(action):
        return subprocess.run(['sh', str(candidate), action], capture_output=True, text=True, timeout=10)

    assert run('status').stdout == 'PICKER_CLASSIC_ABSENT\n'
    assert run('load').stdout == 'PICKER_CLASSIC_LOAD_STAGED\n'
    assert run('load').returncode == 0
    assert marker.is_file()
    assert run('status').stdout == 'PICKER_CLASSIC_ENABLED\n'
    assert all((root / name).read_bytes() == data for name, data in payloads.items())

    owner = root / 'ascent_picker_rt'
    owner.write_bytes(b'unknown owner')
    assert run('status').returncode != 0
    assert run('unload').returncode != 0
    assert marker.is_file() and owner.read_bytes() == b'unknown owner'
    owner.write_bytes(payloads[owner.name])

    assert run('unload').stdout == 'PICKER_CLASSIC_UNLOADED\n'
    assert not marker.exists()
    assert all(not (root / name).exists() for name in payloads if name != 'native-start.sh')
    subprocess.run(['sha256sum', '-c', checksums.name], cwd=root, check=True, capture_output=True)
