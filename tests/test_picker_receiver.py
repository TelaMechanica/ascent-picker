"""Contracts for the concrete receiver adapter (picker_receiver).

A FAKE transport double stands in for a receiver reached over SSH: it records
the shell commands the adapter issues and returns canned device replies. No
hardware, no SSH, no third-party imports. Every BbId is synthesized at runtime
(never a literal device address), so the source privacy checks stay clean.

These pin that the SAME picker_app host logic the offline tests exercise also
drives a wired receiver end to end (document/projection/select/config apply),
and that deploy fails HONESTLY (RECEIVER_BUNDLE_NOT_INSTALLED) when the
hash-pinned receiver binaries are not staged.
"""
from pathlib import Path
import hashlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for entry in (str(ROOT / "host"), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import local_settings            # noqa: E402
import picker_app                # noqa: E402
import picker_receiver           # noqa: E402
import picker_store              # noqa: E402


def bbid(seed):
    """A synthetic BbId built at runtime (never a literal device address)."""
    return ":".join(f"{byte:02X}" for byte in (0x12000000 + seed).to_bytes(4, "big"))


def _user_cfg_json(bb_ids):
    """A /factory/user_cfg.json body carrying the given BbIds as bb_mac_addr_N."""
    import json
    doc = {}
    for i, bb in enumerate(bb_ids):
        doc[f"bb_mac_addr_{i}"] = [f"0x{int(part, 16):02X}" for part in bb.split(":")]
    return json.dumps(doc)


def _status_line(*, result, target="-", commanded="-", cur=-1, outcome=0, phase=0):
    fields = {
        "result": result, "enabled": 1, "active": 2, "cur": cur, "busy": 0,
        "faulted": 0, "outcome": outcome, "phase": phase, "reason": 0,
        "rc_fresh": 0, "rc_enabled": 0, "target": target, "commanded": commanded,
    }
    return "STATUS " + " ".join(f"{k}={v}" for k, v in fields.items()) + "\n"


class FakeTransport:
    """Emulates a reachable receiver by matching the adapter's shell commands."""

    def __init__(self, *, candidates=(), config_absent=True, config_digest=None,
                 cas_reply="PICKER_CONFIG_OK\n", layout="LEGACY_LAYOUT",
                 unreachable=False):
        self.candidates = list(candidates)
        self.config_absent = config_absent
        self.config_digest = config_digest
        self.cas_reply = cas_reply
        self.layout = layout
        self.unreachable = unreachable
        self.commands = []

    def _ok(self, stdout):
        return {"ok": True, "exit": 0, "stdout": stdout, "stderr": ""}

    def run(self, command, timeout=30):
        self.commands.append(command)
        if self.unreachable:
            raise OSError("Receiver is not reachable over SSH")
        if "LAYOUT" in command and "GlassesUI" in command:
            return self._ok(self.layout + "\n")
        if "SELECT BBID" in command:
            m = re.search(r"SELECT BBID ((?:[0-9A-F]{2}:){3}[0-9A-F]{2})", command)
            bb = m.group(1)
            return self._ok(_status_line(result="verified", target=bb, commanded=bb,
                                         cur=0, outcome=1, phase=5))
        if "/127.0.0.1/50126" in command:
            return self._ok(_status_line(result="status"))
        if "/factory/user_cfg.json" in command:
            return self._ok(_user_cfg_json(self.candidates))
        if ".config-lock" in command:
            return self._ok(self.cas_reply)
        if "PICKER_CONFIG_ABSENT" in command:
            if self.config_absent:
                return self._ok("PICKER_CONFIG_ABSENT\n")
            return self._ok(f"{self.config_digest}  {picker_receiver.picker_deploy.ROOT}"
                            "/config.txt\n")
        return self._ok("")


class ReceiverAdapterBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="picker-receiver-")
        os.environ["LOCALAPPDATA"] = self._tmp.name
        self.assertTrue(str(local_settings.config_root()).startswith(self._tmp.name))
        picker_store.clear()

    def tearDown(self):
        self._tmp.cleanup()

    def _save(self, patch):
        cfg = picker_store.load().to_dict()
        for key, value in patch.items():
            if isinstance(value, dict) and isinstance(cfg.get(key), dict):
                cfg[key].update(value)
            else:
                cfg[key] = value
        return picker_app.save(cfg, None)


class BuildReceiver(ReceiverAdapterBase):
    def test_no_host_is_no_receiver(self):
        self.assertIsNone(picker_receiver.build_receiver(host=None))
        self.assertIsNone(picker_receiver.build_receiver(host=""))

    def test_a_host_builds_a_configured_receiver(self):
        rx = picker_receiver.build_receiver(host="198.51.100.7", key="/dev/null")
        self.assertIsInstance(rx, picker_receiver.ConfiguredReceiver)
        self.assertIsInstance(rx, picker_app.Receiver)


class AdapterReads(ReceiverAdapterBase):
    def test_picker_status_parses_the_runtime_reply(self):
        rx = picker_receiver.ConfiguredReceiver(FakeTransport())
        status = rx.picker_status()
        self.assertTrue(status["enabled"])
        self.assertIsNone(status["target"])

    def test_read_t2_returns_membership_from_user_cfg(self):
        rx = picker_receiver.ConfiguredReceiver(
            FakeTransport(candidates=[bbid(1), bbid(2)]))
        fleet = rx.read_t2()
        self.assertTrue(fleet["ok"])
        self.assertEqual(sorted(fleet["candidates"]), sorted([bbid(1), bbid(2)]))

    def test_read_t2_reports_an_unreachable_receiver_rather_than_empty_membership(self):
        rx = picker_receiver.ConfiguredReceiver(FakeTransport(unreachable=True))
        fleet = rx.read_t2()
        self.assertFalse(fleet["ok"])
        self.assertEqual(fleet["candidates"], [])
        self.assertIn("reachable", fleet["reason"])

    def test_config_digest_absent_is_none(self):
        rx = picker_receiver.ConfiguredReceiver(FakeTransport(config_absent=True))
        self.assertIsNone(rx.picker_config_digest())

    def test_config_digest_present_is_returned(self):
        digest = "a" * 64
        rx = picker_receiver.ConfiguredReceiver(
            FakeTransport(config_absent=False, config_digest=digest))
        self.assertEqual(rx.picker_config_digest(), digest)

    def test_config_digest_rejects_a_malformed_reply(self):
        rx = picker_receiver.ConfiguredReceiver(
            FakeTransport(config_absent=False, config_digest="not-a-digest"))
        with self.assertRaises(picker_receiver.ReceiverOperationError):
            rx.picker_config_digest()


class AdapterWrites(ReceiverAdapterBase):
    def _text(self):
        return "ascent_picker_rt v1\ncells 0\n"

    def test_compare_and_swap_ok_on_confirmation(self):
        rx = picker_receiver.ConfiguredReceiver(FakeTransport())
        result = rx.compare_and_swap(self._text(), None)
        self.assertTrue(result.ok)
        self.assertEqual(len(result.sha256), 64)

    def test_compare_and_swap_conflict_is_not_ok(self):
        rx = picker_receiver.ConfiguredReceiver(
            FakeTransport(cas_reply="PICKER_CONFIG_CONFLICT\n"))
        self.assertFalse(rx.compare_and_swap(self._text(), None).ok)

    def test_compare_and_swap_unreachable_is_not_ok_never_raises(self):
        rx = picker_receiver.ConfiguredReceiver(FakeTransport(unreachable=True))
        self.assertFalse(rx.compare_and_swap(self._text(), None).ok)

    def test_compare_and_swap_rejects_an_incomplete_config(self):
        rx = picker_receiver.ConfiguredReceiver(FakeTransport())
        with self.assertRaises(ValueError):
            rx.compare_and_swap("not a picker config", None)


class AdapterSelect(ReceiverAdapterBase):
    def test_request_dispatches_one_verified_select(self):
        rx = picker_receiver.ConfiguredReceiver(FakeTransport())
        result = rx.request(bbid(5))
        self.assertTrue(result["ok"])
        self.assertEqual(result["outcome"], "verified")
        self.assertEqual(result["selected_target"], bbid(5))


class WiredEndToEnd(ReceiverAdapterBase):
    """The same picker_app logic the offline tests drive, now over a transport."""

    def _ack_and_configure(self):
        self._save({"hopper": {"slots": [bbid(1), bbid(2)]},
                    "layout": {"cells": 2}})

    def test_document_projection_select_and_apply_over_the_transport(self):
        self._ack_and_configure()
        transport = FakeTransport(candidates=[bbid(1), bbid(2)])
        rx = picker_receiver.ConfiguredReceiver(transport)

        doc = picker_app.document(rx)
        self.assertIsNotNone(doc["runtime"])
        self.assertTrue(doc["status"]["picker_present"])
        self.assertIsNone(doc["config_digest"])  # none deployed yet

        proj = picker_app.projection(rx)
        self.assertTrue(proj["receiver"]["connected"])
        self.assertTrue(proj["enabled"])
        self.assertEqual(proj["active_valid_count"], 2)

        applied = picker_app.config_apply({}, rx)
        self.assertTrue(applied["ok"])
        self.assertEqual(len(applied["sha256"]), 64)

        out = picker_app.select({"slot": 0, "target_powered": True}, rx)
        self.assertTrue(out["ok"])
        self.assertEqual(out["selected_target"], bbid(1))

    def test_a_cell_absent_from_receiver_membership_is_not_active_valid(self):
        self._ack_and_configure()
        rx = picker_receiver.ConfiguredReceiver(FakeTransport(candidates=[bbid(1)]))
        proj = picker_app.projection(rx)
        self.assertTrue(proj["receiver"]["connected"])
        self.assertEqual(proj["active_valid_count"], 1)
        self.assertFalse(proj["enabled"])  # Picker needs >= 2 valid VTX

    def test_discover_names_bound_vtxs_over_the_transport(self):
        self._ack_and_configure()
        rx = picker_receiver.ConfiguredReceiver(FakeTransport(candidates=[bbid(1), bbid(2)]))
        d = picker_app.discover(rx)
        self.assertTrue(d["connected"])
        self.assertTrue(d["fleet_readable"])
        self.assertEqual(sorted(c["bb_id"] for c in d["candidates"]),
                         sorted([bbid(1), bbid(2)]))

    def test_unreachable_receiver_projection_disconnects_rather_than_fabricating(self):
        self._ack_and_configure()
        rx = picker_receiver.ConfiguredReceiver(FakeTransport(unreachable=True))
        proj = picker_app.projection(rx)
        self.assertFalse(proj["receiver"]["connected"])


class DeployHonesty(ReceiverAdapterBase):
    def test_busy_receiver_refuses_replacement_before_staging(self):
        import caddx_picker_runtime
        import picker_deploy

        commands = []
        def run(command, timeout):
            commands.append(command)
            return {"stdout": "PICKER_PROCESS_RUNNING"}

        receiver = SimpleNamespace(transport=SimpleNamespace(run=run))
        with patch.object(caddx_picker_runtime, "request", return_value={"runtime": {
            "lifecycle": 1, "loaded": 0, "busy": True, "faulted": False,
        }}):
            with self.assertRaisesRegex(ValueError, "software was not stopped"):
                picker_deploy._install_locked(receiver, {})
        self.assertEqual(len(commands), 1)
        self.assertIn("pidof ascent_picker_rt", commands[0])

    def test_failed_install_lock_never_stages_or_releases_another_install(self):
        import picker_deploy

        commands = []
        def run(command, timeout=None):
            commands.append(command)
            if len(commands) == 1:
                return {"stdout": "LEGACY_LAYOUT", "exit": 0}
            return {"stdout": "", "exit": 1}

        receiver = SimpleNamespace(transport=SimpleNamespace(run=run))
        with patch.object(picker_deploy, "_install_locked") as install:
            with self.assertRaisesRegex(ValueError, "lock was not acquired"):
                picker_deploy._install(receiver, {})
        install.assert_not_called()
        self.assertEqual(len(commands), 2)
        self.assertIn("mkdir", commands[1])
        self.assertNotIn("rmdir", commands[1])

    def test_standalone_reads_exact_bundle_without_desktop_modules(self):
        import picker_deploy

        inner = io.BytesIO()
        expected = {}
        with zipfile.ZipFile(inner, "w") as archive:
            for name in picker_deploy.FILES:
                content = name.encode()
                archive.writestr("payload/" + name, content)
                expected[name] = hashlib.sha256(content).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory) / "fixture.zip"
            with zipfile.ZipFile(bundle, "w") as outer:
                outer.writestr("variants/max.zip", inner.getvalue())
            digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
            self.assertEqual(picker_deploy.max_bundle_digests(bundle, sha256=digest), expected)
            with self.assertRaisesRegex(ValueError, "bundle digest"):
                picker_deploy.max_bundle_digests(bundle, sha256="0" * 64)

    def test_picker_removal_status_reports_approved_files_and_attached_libraries(self):
        import picker_deploy

        commands = []
        def run(command, timeout):
            commands.append(command)
            lines = [name + " " + picker_deploy.MAX_PAYLOAD_DIGESTS[name] for name in picker_deploy.FILES]
            lines += ["running yes", "mapped yes", "startup yes", "PICKER_INVENTORY_COMPLETE"]
            return {"stdout": "\n".join(lines), "exit": 0}

        receiver = picker_receiver.ConfiguredReceiver(SimpleNamespace(run=run))
        status = picker_app.removal_status(receiver)
        self.assertEqual(status["installed_version"], "1.2.1")
        self.assertTrue(status["startup_hook_present"])
        self.assertTrue(status["libraries_mapped"])
        self.assertEqual(status["reason"], "PICKER_LIBRARIES_IN_USE")
        self.assertEqual(len(commands), 1)
        self.assertNotIn("kill ", commands[0])
        self.assertNotIn("rm ", commands[0])
        self.assertFalse(picker_app.removal_status(None)["ok"])

    def test_picker_removal_status_reports_shared_native_runtime(self):
        transport = SimpleNamespace(run=lambda *args, **kwargs: {"stdout": "PICKER_SHARED_NATIVE", "exit": 0})
        receiver = picker_receiver.ConfiguredReceiver(transport)
        self.assertEqual(picker_app.removal_status(receiver)["reason"], "PICKER_SHARED_RUNTIME")

    def test_managed_picker_load_needs_a_clean_receiver_and_a_runtime_reply(self):
        import picker_deploy

        fixture = object()
        clean = {"ok": True, "reason": "PICKER_PAYLOAD_ABSENT", "runtime_running": False,
                 "libraries_mapped": False, "startup_hook_present": False}
        with patch.object(picker_deploy, "removal_status", return_value={**clean, "runtime_running": True}):
            with patch.object(picker_deploy, "install") as install:
                self.assertFalse(picker_deploy.managed_load(fixture)["ok"])
                install.assert_not_called()
        with patch.object(picker_deploy, "removal_status", return_value=clean):
            with patch.object(picker_deploy, "install", return_value={"ok": True, "payload_installed": True,
                                                                        "runtime_available": False}) as install:
                result = picker_deploy.managed_load(fixture)
                self.assertFalse(result["ok"])
                self.assertEqual(result["effects"], "POSSIBLE_PARTIAL")
                self.assertEqual(install.call_args.kwargs["max_bundle"].name, "verified-picker-receiver.zip")

    def test_picker_unload_requires_quiescence_and_verifies_removal(self):
        import caddx_picker_runtime
        import picker_deploy

        events = []
        def run(command, timeout):
            marker = next((marker for marker in ("PICKER_UNLOAD_LOCKED", "PICKER_UNLOAD_READY",
                                                    "PICKER_FILES_REMOVED") if "echo " + marker in command), None)
            events.append(marker or "release lock")
            return {"stdout": marker or "", "exit": 0}

        transport = SimpleNamespace(run=run)
        before = {"ok": True, "installed_version": "1.2.1", "runtime_running": True,
                  "reason": "PICKER_OWNER_NOT_QUIESCED"}
        after = {"ok": True, "files_present": False, "startup_hook_present": False,
                 "runtime_running": False, "libraries_mapped": False}
        receiver = picker_receiver.ConfiguredReceiver(transport)
        with patch.object(picker_deploy, "removal_status", side_effect=[before, before, after]):
            with patch.object(caddx_picker_runtime, "quiesce", side_effect=lambda _: events.append("quiesced")):
                result = picker_app.unload({}, receiver)
        self.assertTrue(result["ok"])
        self.assertEqual(events, ["PICKER_UNLOAD_LOCKED", "PICKER_UNLOAD_READY", "quiesced",
                                  "PICKER_FILES_REMOVED", "release lock"])

    def test_picker_unload_preserves_shared_and_busy_installations(self):
        import picker_deploy

        transport = SimpleNamespace(run=lambda *_args, **_kwargs: self.fail("fixture ran a mutation command"))
        receiver = picker_receiver.ConfiguredReceiver(transport)
        for reason in ("PICKER_SHARED_RUNTIME", "PICKER_LIBRARIES_IN_USE", "PICKER_OWNER_BUSY", "PICKER_OWNER_FAULTED"):
            with patch.object(picker_deploy, "removal_status", return_value={"ok": True, "reason": reason}):
                result = picker_app.unload({}, receiver)
                self.assertFalse(result["ok"])
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["effects"], "NONE")

    def test_receiver_without_stat_checks_every_kernel_mapping(self):
        import picker_deploy as deploy

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            shared = directory / deploy.FILES[2]
            shared.write_bytes(b'fixture')
            init = directory / 'init'
            init.write_text(f'LD_PRELOAD={shared} nice -n -6 /ar8030soc/ar_ldy_gnd\n')
            process = directory / 'proc/1'
            entries = process / 'map_files'
            entries.mkdir(parents=True)
            mapped = f'{deploy.ROOT}/{shared.name} (deleted)'
            (process / 'maps').write_text(''.join(
                f'{span} r--p 00000000 00:01 1 {mapped}\n' for span in ('a-b', 'b-c')))
            with patch.object(deploy, 'MAX_PAYLOAD_DIGESTS', {shared.name: hashlib.sha256(b'fixture').hexdigest()}):
                check = deploy._private_mapping().replace('/usrdata/ascent/widget-deps-v1', tmp)
            check = check.replace('/etc/init.d/S99ar8030', str(init)).replace('/proc/', tmp + '/proc/')
            check = check.replace('command -v stat', 'command -v fixture_stat_absent')
            def blocked():
                script = 'set -e; mapped=no; pid=1; ' + check + '\necho "$mapped"'
                return subprocess.check_output(['sh', '-c', script], text=True).strip() == 'yes'
            os.link(shared, entries / 'a-b')
            self.assertTrue(blocked())
            (entries / 'b-c').write_bytes(b'fixture')
            self.assertTrue(blocked())
            (entries / 'b-c').unlink()
            os.link(shared, entries / 'b-c')
            self.assertFalse(blocked())

    def test_shared_tap_requires_the_actual_mapped_inode_and_verified_hook(self):
        import mmap
        import picker_deploy as deploy

        with tempfile.TemporaryDirectory() as tmp:
            name = 'libascent_uart_mirror_tap.so'
            root = Path(tmp) / 'picker'
            root.mkdir()
            old = root / name
            old.write_bytes(b'fixture')
            shared = Path(tmp) / name
            init = Path(tmp) / 'init'
            init.write_text(f'LD_PRELOAD={shared} nice -n -6 /ar8030soc/ar_ldy_gnd\n')
            with patch.multiple(deploy, ROOT=str(root),
                                MAX_PAYLOAD_DIGESTS={name: hashlib.sha256(old.read_bytes()).hexdigest()}):
                command = deploy._private_mapping().replace('/usrdata/ascent/widget-deps-v1', tmp)
                command = command.replace('/etc/init.d/S99ar8030', str(init))
            def blocked():
                script = f'set -e; mapped=no; pid={os.getpid()}; ' + command + '\necho "$mapped"'
                return subprocess.check_output(['sh', '-c', script], text=True).strip() == 'yes'
            with old.open('rb') as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ):
                self.assertTrue(blocked())
                shared.write_bytes(old.read_bytes())
                self.assertTrue(blocked())
                shared.unlink()
                os.link(old, shared)
                self.assertFalse(blocked())
                old.unlink()
                self.assertFalse(blocked())
                old.write_bytes(b'new copy')
                self.assertFalse(blocked())
                overlay = root / 'libascent_frame_overlay.so'
                overlay.write_bytes(b'overlay')
                with overlay.open('rb') as display, mmap.mmap(display.fileno(), 0, access=mmap.ACCESS_READ):
                    self.assertTrue(blocked())
                init.write_text('missing hook')
                self.assertTrue(blocked())

    def test_picker_unload_shell_keeps_vendor_startup_and_removes_verified_owned_files(self):
        import picker_deploy

        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory)
            root = fixture / "picker"
            root.mkdir()
            (root / ".install-lock").mkdir()
            (root / "layout").mkdir()
            preserved = {"config.txt": "fixture config", "layout/ascent_picker_geom": "geometry",
                         "layout/ascent_picker_size": "size", "S99ar8030.orig": "original"}
            for name, content in preserved.items():
                (root / name).write_text(content)
            (root / "runtime.log").write_text("transient")
            boot = fixture / "picker-boot"
            vendor = fixture / "vendor-initialization"
            script = b'#!/bin/sh\n[ "$1" = stop ]\n'
            expected = {}
            for name in picker_deploy.FILES:
                data = script if name == "picker-start.sh" else name.encode()
                target = root / name
                target.write_bytes(data)
                target.chmod(0o755)
                expected[name] = hashlib.sha256(data).hexdigest()
            vendor.write_text(
                "vendor setup\n" + f"LD_PRELOAD={root}/libascent_uart_mirror_tap.so nice -n -6 /ar8030soc/ar_ldy_gnd\n"
                + "different widget setup\n")
            with patch.multiple(picker_deploy, ROOT=str(root), BOOT_SCRIPT=str(boot),
                                MAX_PAYLOAD_DIGESTS=expected):
                command = picker_deploy._unload_command().replace("/etc/init.d/S99ar8030", str(vendor))
                command = command.replace("/etc/init.d/.ascent-picker-init.", str(fixture / ".ascent-picker-init."))
                # The fake processes and isolated files avoid touching the running host.
                command = "pidof() { return 1; }; " + command
                boot.write_bytes(b"unknown startup file")
                refused = subprocess.run(["sh", "-c", command], capture_output=True, timeout=5)
                self.assertNotEqual(refused.returncode, 0)
                self.assertTrue((root / "ascent_picker_rt").exists())
                self.assertIn("LD_PRELOAD", vendor.read_text())
                boot.write_bytes(script)
                removed = subprocess.run(["sh", "-c", command], capture_output=True, timeout=5)
                self.assertEqual(removed.returncode, 0, removed.stderr.decode())
                self.assertEqual(removed.stdout.strip(), b"PICKER_FILES_REMOVED")
                self.assertFalse(boot.exists())
                self.assertEqual({item.name for item in root.iterdir()},
                                 {".install-lock", "config.txt", "layout", "S99ar8030.orig"})
                for name, content in preserved.items():
                    self.assertEqual((root / name).read_text(), content)
                self.assertEqual(vendor.read_text(), "vendor setup\nnice -n -6 /ar8030soc/ar_ldy_gnd\n"
                                                     "different widget setup\n")

    def test_deploy_without_receiver_requires_one(self):
        out = picker_app.deploy({}, None)
        self.assertFalse(out["ok"])
        self.assertEqual(out["outcome"], "receiver_required")

    def test_deploy_fails_honestly_when_binaries_are_not_staged(self):
        # LEGACY layout + no staged payload: the adapter must report
        # RECEIVER_BUNDLE_NOT_INSTALLED and not claim a deploy happened. The
        # device-side probe is read-only, so no device state was changed.
        transport = FakeTransport(layout="LEGACY_LAYOUT")
        rx = picker_receiver.ConfiguredReceiver(transport)
        out = picker_app.deploy({}, rx)
        self.assertFalse(out["ok"])
        self.assertEqual(out["outcome"], "RECEIVER_BUNDLE_NOT_INSTALLED")
        self.assertEqual(out["effects"], "NONE")
        # Only the read-only layout probe ran; nothing that mutates the receiver.
        self.assertTrue(all("mkdir" not in c for c in transport.commands))

    def test_deploy_bundle_not_installed_is_raised_by_the_adapter_directly(self):
        rx = picker_receiver.ConfiguredReceiver(FakeTransport(layout="LEGACY_LAYOUT"))
        with self.assertRaises(picker_receiver.ReceiverBundleNotInstalled):
            rx.deploy({})


if __name__ == "__main__":
    unittest.main()


class SparseRackStatus(unittest.TestCase):
    def test_reserved_peer_is_not_a_live_link(self):
        from caddx_picker_runtime import parse
        line = _status_line(result="status").rstrip() + " lifecycle=1 loaded=1 linked="
        reserved = ":".join(("66", "00", "00", "00"))
        with self.assertRaisesRegex(ValueError, "inconsistent live peer"):
            parse(line + reserved + "\n")
        neighbor = reserved[:-1] + "1"
        self.assertEqual(parse(line + neighbor + "\n")["linked"], neighbor)

    def test_verified_position_uses_configured_cells_not_active_count(self):
        from caddx_picker_runtime import parse
        for cell in (3, 4):
            line = _status_line(result="verified", target=bbid(1), commanded=bbid(1),
                                cur=cell, outcome=1, phase=5)
            with self.assertRaises(ValueError):
                parse(line)
            status = line.rstrip() + " configured=6 pwm_slots=1\n"
            self.assertEqual(parse(status)["cur"], cell)
            for invalid in (1, cell, 9):
                with self.assertRaises(ValueError):
                    parse(status.replace("configured=6", f"configured={invalid}"))
