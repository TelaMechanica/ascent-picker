"""Contracts for the vendored standalone Picker host backend (picker_app).

Generated identities only; no hardware access and no third-party imports. The
tests pin the honest offline/receiver-gated split: the config surface works with
no receiver, and every receiver-dependent operation reports that it needs one
rather than inventing device state. A minimal fake receiver proves the same code
paths drive a wired receiver.
"""
from pathlib import Path
import json
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
for entry in (str(ROOT / "host"), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import caddx_picker as cp           # noqa: E402
import local_settings              # noqa: E402
import picker_app                  # noqa: E402
import picker_store                # noqa: E402


def bbid(seed):
    """A synthetic BbId built at runtime (never a literal device address)."""
    return ":".join(f"{byte:02X}" for byte in (0x12000000 + seed).to_bytes(4, "big"))


class FakeReceiver:
    """Enough of the Receiver interface for the wired-path tests."""

    def __init__(self, candidates, *, running=True):
        self.candidates = list(candidates)
        self.running = running
        self.last_request = None

    def picker_status(self):
        if not self.running:
            raise RuntimeError("picker runtime not loaded")
        return {"enabled": True, "busy": False, "faulted": False, "active": 2,
                "target": None, "commanded": None, "rc_enabled": False}

    def read_t2(self):
        return {"ok": True, "candidates": list(self.candidates)}

    def picker_config_digest(self):
        return "deadbeef"

    def compare_and_swap(self, text, expected_digest):
        class R:
            ok = True
            sha256 = "feedface"
        self.last_text = text
        return R()

    def request(self, target):
        self.last_request = target
        return {"ok": True, "outcome": "verified", "target": target,
                "selected_target": target,
                "runtime": {"enabled": True, "busy": False, "faulted": False,
                            "phase": 5, "target": target, "commanded": target}}


class PickerHostBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="picker-host-")
        import os
        os.environ["LOCALAPPDATA"] = self._tmp.name
        self.assertTrue(str(local_settings.config_root()).startswith(self._tmp.name))
        picker_store.clear()

    def tearDown(self):
        self._tmp.cleanup()

    def _save(self, patch):
        # The UI always saves the full cloned config; mirror that so a partial
        # change never drops other stored fields.
        cfg = picker_store.load().to_dict()
        for key, value in patch.items():
            if isinstance(value, dict) and isinstance(cfg.get(key), dict):
                cfg[key].update(value)
            else:
                cfg[key] = value
        return picker_app.save(cfg, None)

    def _write_fleet(self, entries):
        path = picker_app._fleet_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema": picker_app.FLEET_SCHEMA,
                                    "entries": entries}), encoding="utf-8")


class DisplayOptions(PickerHostBase):
    def test_hidden_rack_without_peer_reporting(self):
        slots = [bbid(3), bbid(4), bbid(1), bbid(2), None, None]
        for single, glyph in ((True, False), (False, True), (True, True)):
            rx = FakeReceiver(slots[2:4])
            self._save({"layout": {"cells": 6, "visible": False, "single_box": single,
                                   "glyph_only": glyph}, "hopper": {"slots": slots}})
            before = picker_store.load().to_dict()
            self.assertTrue(picker_app.config_apply({}, rx)["ok"])
            self.assertIn("display_hidden 1", rx.last_text.splitlines())
            self.assertIn("rc_enabled 0", rx.last_text.splitlines())
            self.assertNotIn("osd_mode", rx.last_text)
            self.assertEqual(before, picker_store.load().to_dict())
            for slot in (2, 3):
                self.assertTrue(picker_app.select({"slot": slot, "target_powered": True}, rx)["ok"])
                self.assertEqual(rx.last_request, slots[slot])

    def test_missing_status_does_not_downgrade_display(self):
        self._save({"layout": {"visible": False, "single_box": True}})
        rx = FakeReceiver([bbid(1), bbid(2)], running=False)
        self.assertFalse(picker_app.config_apply({}, rx)["ok"])
        self.assertFalse(hasattr(rx, "last_text"))

    def test_live_peer_and_modes(self):
        rx = FakeReceiver([bbid(1), bbid(2)])
        self._save({"layout": {"visible": True, "single_box": True, "glyph_only": True}})
        self.assertFalse(picker_app.config_apply({}, rx)["ok"])
        self.assertFalse(hasattr(rx, "last_text"))
        rx.picker_status = lambda: {"linked": bbid(2), "target": bbid(1), "enabled": True}
        self.assertEqual(picker_app.discover(rx)["linked_bb_id"], bbid(2))
        self.assertTrue(picker_app.config_apply({}, rx)["ok"])
        self.assertIn("osd_mode 1 1", rx.last_text)
        rx.picker_status = lambda: {"linked": None, "target": bbid(1)}
        self.assertIsNone(picker_app.discover(rx)["linked_bb_id"])


class OfflineConfigSurface(PickerHostBase):
    def test_document_works_with_no_receiver_and_names_the_reason(self):
        doc = picker_app.document(None)
        self.assertEqual(doc["schema"], picker_store.SCHEMA)
        self.assertIn("cells", doc)
        self.assertIsNone(doc["runtime"])
        self.assertEqual(doc["runtime_reason"], picker_app.NO_RECEIVER)
        self.assertFalse(doc["status"]["picker_present"])
        self.assertIsNone(doc["selected_target"])

    def test_host_only_document_skips_the_receiver_round_trip(self):
        doc = picker_app.document(None, host_only=True)
        self.assertIsNone(doc["runtime"])
        self.assertIsNone(doc["runtime_reason"])
        self.assertNotIn("config_digest", doc)

    def test_old_ack_field_is_ignored_without_changing_saved_settings(self):
        saved = cp.PickerConfig(park_enabled=False).to_dict()
        self.assertNotIn("acknowledged", saved)
        for old in (True, False):
            restored = cp.PickerConfig.from_dict(dict(saved, acknowledged=old))
            self.assertEqual(restored.to_dict(), saved)

    def test_save_round_trip_through_the_local_store(self):
        doc = picker_app.save({"layout": {"cells": 4}}, None)
        self.assertEqual(doc["config"]["layout"]["cells"], 4)
        self.assertEqual(picker_store.load().layout.cells, 4)

    def test_fleet_file_populates_options_and_withholds_receiver_kind(self):
        self._write_fleet([
            {"bb_id": bbid(1), "nickname": "Alpha", "kind": "aircraft_vtx"},
            {"bb_id": bbid(2), "nickname": "Bravo", "kind": "aircraft_vtx"},
            {"bb_id": bbid(9), "nickname": "MyVrx", "kind": "receiver"},
        ])
        options = picker_app.document(None)["fleet_options"]
        names = sorted(o["nickname"] for o in options)
        self.assertEqual(names, ["Alpha", "Bravo"])  # receiver kind withheld

    def test_missing_or_malformed_fleet_file_is_no_options_never_a_crash(self):
        self.assertEqual(picker_app.fleet_entries(), [])
        picker_app._fleet_path().parent.mkdir(parents=True, exist_ok=True)
        picker_app._fleet_path().write_text("{not json", encoding="utf-8")
        self.assertEqual(picker_app.fleet_entries(), [])


class ReceiverGating(PickerHostBase):
    def test_projection_without_receiver_is_disabled_and_disconnected(self):
        p = picker_app.projection(None)
        self.assertFalse(p["receiver"]["connected"])
        self.assertFalse(p["enabled"])
        self.assertEqual(p["receiver"]["reason"], picker_app.NO_RECEIVER)

    def test_discover_runtime_rc_and_fleet_admin_all_gate_without_a_receiver(self):
        self.assertFalse(picker_app.discover(None)["connected"])
        self.assertIsNone(picker_app.runtime_status(None)["runtime"])
        self.assertFalse(picker_app.rc_status(None)["ok"])
        self.assertFalse(picker_app.receiver_fleet_read(None)["ok"])
        self.assertFalse(picker_app.receiver_fleet_apply({}, None)["ok"])
        self.assertEqual(picker_app.claim_start({}, None)["outcome"], "receiver_required")
        self.assertEqual(picker_app.update_enroll_start({}, None)["outcome"], "receiver_required")

    def test_discover_keeps_runtime_when_fleet_is_unavailable(self):
        class UnreadableFleet(FakeReceiver):
            def read_t2(self):
                raise OSError("fleet did not answer")

        result = picker_app.discover(UnreadableFleet([]))
        self.assertTrue(result["connected"])
        self.assertTrue(result["picker_present"])
        self.assertTrue(result["runtime"]["enabled"])
        self.assertFalse(result["fleet_readable"])

        result = picker_app.discover(UnreadableFleet([], running=False))
        self.assertTrue(result["receiver_configured"])
        self.assertFalse(result["connected"])
        self.assertFalse(result["picker_present"])
        self.assertFalse(result["fleet_readable"])

    def test_rc_control_is_device_owned(self):
        self.assertEqual(picker_app.rc_control({}, None)["code"], "DEVICE_OWNED")

    def test_config_apply_without_receiver_reports_it_rather_than_pretending(self):
        out = picker_app.config_apply({}, None)
        self.assertFalse(out["ok"])
        self.assertEqual(out["reason"], picker_app.NO_RECEIVER)


class SelectResolution(PickerHostBase):
    def test_select_refuses_an_empty_slot(self):
        out = picker_app.select({"slot": 0, "target_powered": True}, None)
        self.assertEqual(out["refusal"]["code"], "EMPTY_SLOT")

    def test_select_hard_rule_requires_confirmed_target_power(self):
        self._save({"hopper": {"slots": [bbid(1)]}})
        out = picker_app.select({"slot": 0}, None)
        self.assertEqual(out["refusal"]["code"], "TARGET_POWER_UNCONFIRMED")

    def test_select_resolves_slot_but_needs_a_receiver_to_dispatch(self):
        self._save({"hopper": {"slots": [bbid(1)]}})
        out = picker_app.select({"slot": 0, "target_powered": True}, None)
        self.assertEqual(out["outcome"], "receiver_required")
        self.assertEqual(out["target"], bbid(1))

    def test_nickname_resolves_host_side_and_fails_closed_when_ambiguous(self):
        self._write_fleet([
            {"bb_id": bbid(1), "nickname": "Twin", "kind": "aircraft_vtx"},
            {"bb_id": bbid(2), "nickname": "Twin", "kind": "aircraft_vtx"},
        ])
        out = picker_app.select({"nickname": "Twin", "target_powered": True}, None)
        self.assertEqual(out["refusal"]["code"], "NICKNAME_UNRESOLVED")

    def test_nickname_resolves_to_exact_bbid_then_needs_a_receiver(self):
        self._write_fleet([{"bb_id": bbid(3), "nickname": "Solo", "kind": "aircraft_vtx"}])
        out = picker_app.select({"nickname": "Solo", "target_powered": True}, None)
        self.assertEqual(out["outcome"], "receiver_required")
        self.assertEqual(out["target"], bbid(3))

    def test_explicit_bad_bbid_is_refused(self):
        out = picker_app.select({"target_bb_id": "not-a-bbid", "target_powered": True}, None)
        self.assertEqual(out["outcome"], "refused")
        self.assertEqual(out["effects"], "NONE")


class WiredReceiverPaths(PickerHostBase):
    def test_rack_visibility_roundtrip_and_legacy_default(self):
        for count in (2, 6, 8):
            picker_store.clear()
            slots = [bbid(i + 1) for i in range(count)]
            rx = FakeReceiver(slots)
            self._save({"layout": {"cells": count}, "hopper": {"slots": slots}})
            path = picker_store.store_path()
            original = json.loads(path.read_text(encoding="utf-8"))
            self.assertIs(original["config"]["layout"]["visible"], False)
            for setting in (False, True, None):
                layout = original["config"]["layout"]
                if setting is None:
                    del layout["visible"]
                else:
                    layout["visible"] = setting
                path.write_text(json.dumps(original), encoding="utf-8")
                expected = setting is not False
                view = picker_app.document(rx)
                self.assertIs(view["config"]["layout"]["visible"], expected)
                self.assertEqual([c["bb_id"] for c in view["cells"]], slots)
                self.assertTrue(picker_app.config_apply({}, rx)["ok"])
                self.assertIn("display_hidden " + str(int(not expected)), rx.last_text.splitlines())
                for slot in (count - 1, 0):
                    self.assertTrue(picker_app.select({"slot": slot, "target_powered": True}, rx)["ok"])
                    self.assertEqual(rx.last_request, slots[slot])

    def test_wired_receiver_drives_document_projection_and_select(self):
        self._save({"hopper": {"slots": [bbid(1), bbid(2)]},
                    "layout": {"cells": 2}})
        rx = FakeReceiver([bbid(1), bbid(2)])
        doc = picker_app.document(rx)
        self.assertIsNotNone(doc["runtime"])
        self.assertTrue(doc["status"]["picker_present"])
        self.assertEqual(doc["config_digest"], "deadbeef")
        p = picker_app.projection(rx)
        self.assertTrue(p["receiver"]["connected"])
        self.assertTrue(p["enabled"])
        self.assertEqual(p["active_valid_count"], 2)
        applied = picker_app.config_apply({}, rx)
        self.assertTrue(applied["ok"])
        out = picker_app.select({"slot": 0, "target_powered": True}, rx)
        self.assertTrue(out["ok"])
        self.assertEqual(rx.last_request, bbid(1))

    def test_a_cell_not_in_the_receiver_fleet_is_not_active_valid(self):
        self._save({"hopper": {"slots": [bbid(1), bbid(2)]},
                    "layout": {"cells": 2}})
        rx = FakeReceiver([bbid(1)])  # only one of the two configured is a member
        p = picker_app.projection(rx)
        self.assertTrue(p["receiver"]["connected"])
        self.assertEqual(p["active_valid_count"], 1)
        self.assertFalse(p["enabled"])  # Picker needs >= 2 valid VTX

    def test_runtime_read_error_is_surfaced_as_a_reason_not_raised(self):
        rx = FakeReceiver([], running=False)
        status = picker_app.runtime_status(rx)
        self.assertIsNone(status["runtime"])
        self.assertIn("not loaded", status["runtime_reason"])


if __name__ == "__main__":
    unittest.main()
