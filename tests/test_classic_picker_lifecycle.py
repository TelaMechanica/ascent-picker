"""Exercise the Ascent VRX Picker worker on a local synthetic receiver filesystem."""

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
    stage = tmp_path / 'ascent-picker-classic-staged'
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
    script = script.replace('/tmp/ascent-', str(tmp_path / 'ascent-'))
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
    # Simulate a restart following a power cut. No persistent lock or stage
    # should need manual cleanup, and a live lock must still block a write.
    lock = tmp_path / 'ascent-picker-lifecycle'
    lock.mkdir()
    assert run('load').returncode == 4
    assert not marker.exists()
    lock.rmdir()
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


def test_startup_publish_is_atomic(tmp_path):
    source = Path(__file__).resolve().parents[1] / 'receiver' / 'stage-classic-startup.sh'
    script = source.read_text().replace('/usrdata/ascent', str(tmp_path)).replace('/tmp/ascent-', str(tmp_path / 'ascent-'))
    stage = tmp_path / 'ascent-classic-startup-input'
    root = tmp_path / 'native-widgets-v1'
    stage.mkdir()
    for digest, name in re.findall(r'^([0-9a-f]{64})  (.*)$', script, re.M):
        (stage / name).write_text(name)
        script = script.replace(digest, sha256(name.encode()).hexdigest())
    script = script.replace('sync\n', ':\n')

    def run(command):
        return subprocess.run(['sh', '-c', command], capture_output=True, text=True, timeout=10)

    assert run(script.replace('mv -T', 'kill -KILL $$\nmv -T')).returncode != 0
    assert not root.exists()
    (tmp_path / 'ascent-classic-startup-lock').rmdir()
    assert run(script).stdout == 'CLASSIC_WIDGET_STARTUP_STAGED\n'
    assert (root / '.enabled').is_file()
    assert (tmp_path / 'widget_state').is_dir()
    (root / 'ascent_map_engine').write_text('preserve')
    assert run(script).returncode == 3
    assert (root / 'ascent_map_engine').read_text() == 'preserve'
