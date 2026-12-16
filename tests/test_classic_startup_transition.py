"""Exercise the shared dependency worker with inert receiver files."""
from hashlib import sha256
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import unittest


RECEIVER = Path(__file__).resolve().parents[1] / 'receiver'


class StartupChange(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent = Path(tmp.name)
        self.root = self.parent / 'native-widgets-v1'
        self.stage = self.parent / 'ascent-classic-startup-input'
        self.state = self.parent / 'widget_state'
        for folder in (self.root, self.stage, self.state):
            folder.mkdir()
        self.source = (RECEIVER / 'change-classic-startup.sh').read_text()
        self.source = self.source.replace('/usrdata/ascent', str(self.parent)).replace(
            '/tmp/ascent-', str(self.parent / 'ascent-')).replace('        sync\n', '        :\n')
        self.old, self.new = {}, {}
        for name, old, new in re.findall(r'^(\S+) ([a-f0-9]{64}) ([a-f0-9]{64}|same)$',
                                         self.source, re.M):
            self.old[name] = ('old ' + name).encode()
            self.new[name] = self.old[name] if new == 'same' else ('new ' + name).encode()
            self.source = self.source.replace(old, sha256(self.old[name]).hexdigest())
            if new != 'same':
                self.source = self.source.replace(new, sha256(self.new[name]).hexdigest())
        self.assertEqual(len(self.old), 8)
        for name, data in self.old.items():
            path = self.root / name
            path.write_bytes(data)
            if name.endswith('.sh'):
                path.chmod(0o755)
        (self.root / '.enabled').touch()
        self.retained = [self.root / n for n in ('ascent_picker_rt', 'ascent_map_engine',
                         'gui_run.original.sh', 'fpv_gnd_run.original.sh', 'layout.conf')]
        self.retained += [self.state / name for name in ('picker.enabled', 'mapster.enabled')]
        for f in self.retained:
            f.write_bytes(b'untouched')
        self.identities = {f: f.stat().st_ino for f in self.retained}

    def action(self, direction, interrupt=None, expected=0):
        for name, data in (self.new if direction == 'upgrade' else self.old).items():
            (self.stage / name).write_bytes(data)
        source = self.source
        if interrupt:
            source = source.replace('        tmp=\'\'\n',
                '        tmp=\'\'\n        [ "$name" != "' + interrupt + '" ] || exit 98\n')
        r = subprocess.run(['sh', '-c', source, 'worker', direction],
                           capture_output=True, text=True, timeout=5)
        self.assertEqual(r.returncode, expected, r.stderr)
        self.assertEqual(r.stdout, '' if expected else 'CLASSIC_WIDGET_STARTUP_VERIFIED\n')
        for f, inode in self.identities.items():
            self.assertEqual((f.stat().st_ino, f.read_bytes()), (inode, b'untouched'))
        if not expected:
            self.assertEqual({name: (self.root / name).read_bytes() for name in self.old},
                             self.new if direction == 'upgrade' else self.old)

    def test_resume_or_rollback_at_each_boundary(self):
        for name in ('uart-launch.sh', 'manifest.json', 'payload.sha256'):
            for recovery in ('upgrade', 'rollback'):
                self.action('upgrade', name, 98)
                self.action(recovery)
                self.action('rollback')
                self.action('upgrade')
                self.action('rollback', name, 98)
                self.action(recovery)
                self.action('rollback')

    def test_conflict_foreign_partial_and_symlink_refused(self):
        lock = self.parent / 'ascent-picker-lifecycle'
        lock.mkdir()
        self.action('upgrade', expected=4)
        lock.rmdir()
        pin = self.root / 'payload.sha256'
        pin.write_bytes(self.new[pin.name])
        self.action('upgrade', expected=3)
        pin.write_bytes(b'foreign')
        self.action('rollback', expected=3)
        pin.unlink()
        pin.symlink_to(self.stage / pin.name)
        self.action('upgrade', expected=3)
        self.assertTrue(pin.is_symlink())
        self.assertEqual((self.root / 'uart-launch.sh').read_bytes(), self.old['uart-launch.sh'])

    def test_worker_generation_rejects_drift(self):
        from tools.build_classic_picker_package import OBSERVER_PINS, PRIOR_MANIFEST, observer_workers
        stage = (RECEIVER / 'stage-classic-startup.sh').read_bytes()
        lifecycle = (RECEIVER / 'classic-picker-lifecycle.sh').read_bytes()
        updated, compatible = observer_workers(stage, lifecycle)
        self.assertIn(PRIOR_MANIFEST.encode(), compatible)
        self.assertIn(OBSERVER_PINS[PRIOR_MANIFEST].encode(), compatible)
        for old, new in OBSERVER_PINS.items():
            self.assertNotIn(old.encode(), updated)
            self.assertIn(new.encode(), updated)
        for inputs in ((stage + stage, lifecycle), (updated, lifecycle), (stage, compatible)):
            with self.assertRaises(ValueError):
                observer_workers(*inputs)
