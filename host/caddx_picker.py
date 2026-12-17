"""Picker config, input projection primitives and host legacy-mutation gate.

Ordinary RF transactions/arming are receiver-owned. Retired host transaction
models are preserved in tests/reference/picker_model.py, outside shipping runtime.
"""
from __future__ import annotations

import re
import struct
import threading
import time

# --- CRSF channel geometry (shared with caddx_rc_actions / caddx_hid) --------
RC_MIN, RC_MID, RC_MAX = 172, 992, 1811

# Bridge flat-fleet frame capacity (firmware .../picker.h PICKER_ROW_MAX).
MAX_SLOTS = 36

# A resting detent jitters a few counts; a position must clear this before the
# binding treats it as a new detent.
DEFAULT_HYSTERESIS = 40
# A position must be steady this long before it counts -- defeats sweep/bounce.
DEFAULT_HOLD_STABLE_S = 0.4
# Default countdown before a switch commits; the operator can abort within it.
DEFAULT_ARM_DELAY_S = 3.0
# How long to wait for the new target to reach stable CONNECT before rollback.
# DEPRECATED by the link-driven window below; kept for config round-trip only.
DEFAULT_CONNECT_TIMEOUT_S = 6.0

# --- link-driven acquisition window (red-team PICKER_STANDBY_19_2_14) --------
# The target must be verified by the REAL link state, never by the picker's
# `[RF REACQUIRED]`/`[NO REACQUISITION]` verdict (an observation-timeout that
# misclassifies the target). LOCK is "still acquiring, keep waiting"; only
# CONNECT (with the right identity) is success.
#
# Window sizing, RECONCILED 2026-10-14 (see PICKER_15S_40S_SAME_B_MAX_EFFORT_TRACE):
# the earlier "Drone A acquires ~40 s" was an ARTEFACT. That ~40 s was the picker
# harness's own `--watch 40` window expiring, not A's radio -- in the verified-A
# runs A actually linked ~0-2 s AFTER the full-whitelist restore. We keep a
# generous 60 s floor regardless: it is a safe upper bound and still defeats the
# picker's short-window misclassification. Do NOT cite "A is ~40 s slow".
MIN_ACQUIRE_WINDOW_S = 60.0
DEFAULT_ACQUIRE_WINDOW_S = 60.0
DEFAULT_POLL_INTERVAL_S = 1.0
# A landing must hold CONNECT continuously for this long before it counts as a
# verified switch. A single CONNECT poll can be a transient blip during
# re-acquisition; requiring a short dwell is the "stable CONNECT" the red-team
# asked for. It is deliberately small -- a real link holds trivially, and the
# generous acquisition window above still tolerates a slow target.
DEFAULT_CONNECT_STABLE_S = 2.0
# After ANY terminal outcome the picker locks out further switches for this long,
# so a failing switch is never retried in a loop (each retry strands the link and
# holds the units at max power -> overheat; HARD RULES, PICKER_STATE.md).
DEFAULT_COOLDOWN_S = 20.0

# 3-state link enum, mirrored from caddx_picker_link so the decision core carries
# no import. Only CONNECT is "done"; any other value keeps the window open.
LINK_IDLE, LINK_LOCK, LINK_CONNECT = 0, 1, 2

INPUT_CAROUSEL = "carousel"   # one button: each confirmed press advances a slot
INPUT_BANDS = "bands"         # N-position switch: each detent is a slot
INPUT_MODES = (INPUT_CAROUSEL, INPUT_BANDS)

SOURCE_SELF = "self"          # channels Ascent Control generates (HID/sticks)
SOURCE_OBSERVED = "observed"  # channels pushed to us by a flight controller
SOURCES = (SOURCE_SELF, SOURCE_OBSERVED)

GUI_CMD_SET_STANDBY_MODE = 56  # 0x38; frame -> ar_ldy_gnd :2767 -> SG-35 to Sky

_BB_RE = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){3}$")
# Built at runtime (never as a literal) so the public source carries no
# device-address-shaped token; these are the all-zero / all-ones reserved values.
_BB_SENTINELS = {":".join([pair] * 4) for pair in ("00", "FF")}


class PickerError(RuntimeError):
    def __init__(self, code: str, message: str, evidence=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.evidence = evidence or {}


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def normalize_bb_id(raw: object) -> str:
    """Canonical uppercase 4-byte colon-hex (dashes accepted), or raise. Rejects the two sentinels.

    The picker/RF layer is BbId-exact; a nickname or a sentinel must never reach
    a switch. Kept local (no import) so this module stays dependency-free.
    """
    if not isinstance(raw, str):
        raise PickerError("BBID_NOT_STRING", "a BbId must be a string",
                          {"value": raw})
    s = raw.strip().upper().replace("-", ":")
    if not _BB_RE.match(s):
        raise PickerError("BBID_INVALID",
                          f"BbId must be four colon-separated hex bytes, got {raw!r}", {"value": raw})
    if s in _BB_SENTINELS:
        raise PickerError("BBID_SENTINEL",
                          f"{s} is a sentinel, not a real unit", {"value": s})
    return s


# --- the over-air standby frame (ar_ldy_gnd socket_xdata server, TCP 2767) ---
def standby_frame(mode: int, *, sub_chn: int = 0, seq: int = 0) -> bytes:
    """Build the GUI_CMD_SET_STANDBY_MODE frame. mode 1=standby on, 0=off.

    Wire (proven against ar_ldy_gnd 19.2.14): 8-byte header + payload.
      [0,1] magic 0x258E LE  [2] xor cksum over bytes[3..8+len)
      [3] seq (ignored)  [4] sub_chn  [5] flags(0)  [6,7] len u16 LE  [8..] payload
    payload = [cmd=56][mode].
    """
    if mode not in (0, 1):
        raise PickerError("STANDBY_BAD_MODE", "mode must be 0 or 1",
                          {"mode": mode})
    payload = bytes([GUI_CMD_SET_STANDBY_MODE, mode])
    h = bytearray(8)
    h[0], h[1] = 0x8E, 0x25
    h[3] = seq & 0xFF
    h[4] = sub_chn & 0xFF
    h[5] = 0x00
    h[6] = len(payload) & 0xFF
    h[7] = (len(payload) >> 8) & 0xFF
    body = bytes(h) + payload
    cks = 0
    for b in body[3:8 + len(payload)]:
        cks ^= b
    return body[:2] + bytes([cks]) + body[3:]


class InputBinding:
    """Map one input channel onto a hopper slot action.

    `bands`    : N-position switch. A list of {min, max, slot}; the settled
                 detent names a slot and a confirmed change selects it.
    `carousel` : one button. A confirmed rising edge advances to the next slot
                 (wrapping over `slot_count`).

    No mode is a default: a binding with no shape does nothing, because guessing
    that a switch is a button (or vice versa) would switch aircraft for reasons
    the operator did not ask for.
    """

    def __init__(self, *, mode: str | None = None, channel: int = 1,
                 source: str = SOURCE_SELF, bands=None, slot_count: int = 0,
                 button_threshold: int = RC_MID,
                 hysteresis: int = DEFAULT_HYSTERESIS,
                 hold_stable_s: float = DEFAULT_HOLD_STABLE_S,
                 require_valid: bool = True, enabled: bool = True):
        if mode is not None and mode not in INPUT_MODES:
            raise PickerError("INPUT_BAD_MODE",
                              f"mode must be one of {INPUT_MODES}", {"mode": mode})
        if not 1 <= int(channel) <= 16:
            raise PickerError("INPUT_BAD_CHANNEL",
                              f"channel must be 1..16, got {channel}",
                              {"channel": channel})
        if source not in SOURCES:
            raise PickerError("INPUT_BAD_SOURCE",
                              f"source must be one of {SOURCES}", {"source": source})
        self.mode = mode
        self.channel = int(channel)
        self.source = source
        self.enabled = bool(enabled)
        self.require_valid = bool(require_valid)
        self.hysteresis = max(0, int(hysteresis))
        self.hold_stable_s = max(0.0, float(hold_stable_s))
        self.button_threshold = int(button_threshold)
        self.slot_count = max(0, int(slot_count))
        self.bands = [self._check_band(b) for b in (bands or [])]

        self._last_value: int | None = None     # last value we acted on
        self._pending_slot: int | None = None    # detent awaiting debounce
        self._pending_since: float = 0.0
        self._last_slot: int | None = None        # slot currently selected
        self._button_down: bool = False           # carousel edge state

    @staticmethod
    def _check_band(b) -> dict:
        try:
            lo, hi, s = int(b["min"]), int(b["max"]), int(b["slot"])
        except (KeyError, TypeError, ValueError):
            raise PickerError("INPUT_BAD_BAND",
                              "each band needs min, max and slot", {"band": b})
        if lo > hi:
            raise PickerError("INPUT_BAD_BAND",
                              f"band min {lo} above max {hi}", {"band": b})
        if not 0 <= s < MAX_SLOTS:
            raise PickerError("INPUT_BAD_BAND",
                              f"band slot {s} out of range 0..{MAX_SLOTS-1}",
                              {"band": b})
        return {"min": lo, "max": hi, "slot": s}

    def slot_for(self, value: int) -> int | None:
        """Which slot a raw channel value names (no debounce), or None."""
        v = _clamp(int(value), RC_MIN, RC_MAX)
        if self.mode == INPUT_BANDS:
            for b in self.bands:
                if b["min"] <= v <= b["max"]:
                    return b["slot"]
            return None
        return None

    def decide(self, value: int, *, valid: bool = True,
               now: float | None = None) -> tuple | None:
        """Return a confirmed action or None.

        ('select', slot) -- bands mode, a new detent settled.
        ('advance',)     -- carousel mode, a confirmed button press.
        None             -- nothing to do (no change, debouncing, or frozen).
        """
        if not self.enabled or self.mode is None:
            return None
        now = time.monotonic() if now is None else now

        # Validity gate: a failsafe/invalid input freezes the binding and
        # forgets any in-flight debounce, so it can never act on bad input.
        if self.require_valid and not valid:
            self._pending_slot = None
            self._pending_since = 0.0
            self._button_down = False
            return None

        v = _clamp(int(value), RC_MIN, RC_MAX)

        if self.mode == INPUT_CAROUSEL:
            down = v >= self.button_threshold
            fired = down and not self._button_down
            self._button_down = down
            if fired:
                self._last_value = v
                return ("advance",)
            return None

        # bands mode -- edge-triggered + debounced
        slot = self.slot_for(v)
        if slot is None:
            # between bands: no opinion, drop any pending detent
            self._pending_slot = None
            self._pending_since = 0.0
            return None
        # Jitter smaller than hysteresis around the last acted value is ignored.
        if (self._last_value is not None and self._last_slot == slot
                and abs(v - self._last_value) < self.hysteresis):
            return None
        if slot != self._pending_slot:
            self._pending_slot = slot
            self._pending_since = now
        # Has this detent been steady long enough? With hold_stable_s == 0 this
        # passes on first sight; with a hold it waits across calls (debounce).
        if (now - self._pending_since) < self.hold_stable_s:
            return None
        if slot == self._last_slot:
            self._last_value = v
            return None
        self._last_slot = slot
        self._last_value = v
        self._pending_slot = None
        return ("select", slot)

    def reset(self) -> None:
        self._last_value = None
        self._pending_slot = None
        self._pending_since = 0.0
        self._last_slot = None
        self._button_down = False

    def to_dict(self) -> dict:
        return {
            "mode": self.mode, "channel": self.channel, "source": self.source,
            "enabled": self.enabled, "require_valid": self.require_valid,
            "bands": list(self.bands), "slot_count": self.slot_count,
            "button_threshold": self.button_threshold,
            "hysteresis": self.hysteresis, "hold_stable_s": self.hold_stable_s,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "InputBinding":
        d = d or {}
        return cls(mode=d.get("mode"), channel=d.get("channel", 1),
                   source=d.get("source", SOURCE_SELF), bands=d.get("bands"),
                   slot_count=d.get("slot_count", 0),
                   button_threshold=d.get("button_threshold", RC_MID),
                   hysteresis=d.get("hysteresis", DEFAULT_HYSTERESIS),
                   hold_stable_s=d.get("hold_stable_s", DEFAULT_HOLD_STABLE_S),
                   require_valid=d.get("require_valid", True),
                   enabled=d.get("enabled", True))


class Hopper:
    """Ordered VTX slots. slots[i] is the BbId for position i, or None (empty)."""

    def __init__(self, slots=None):
        raw = list(slots or [])
        if len(raw) > MAX_SLOTS:
            raise PickerError("HOPPER_TOO_LARGE",
                              f"at most {MAX_SLOTS} slots, got {len(raw)}",
                              {"count": len(raw)})
        self.slots: list[str | None] = []
        seen: set[str] = set()
        for i, s in enumerate(raw):
            if s in (None, "", "empty"):
                self.slots.append(None)
                continue
            bb = normalize_bb_id(s)
            if bb in seen:
                raise PickerError("HOPPER_DUPLICATE",
                                  f"{bb} appears in more than one slot",
                                  {"bb_id": bb, "slot": i})
            seen.add(bb)
            self.slots.append(bb)

    def bbid_at(self, slot: int) -> str | None:
        if 0 <= slot < len(self.slots):
            return self.slots[slot]
        return None

    def assigned(self) -> list[str]:
        return [s for s in self.slots if s]

    def validate_against(self, candidates) -> list[dict]:
        """Refusals for any assigned slot whose BbId is not a live candidate."""
        cand = {normalize_bb_id(c) for c in (candidates or [])}
        out = []
        for i, s in enumerate(self.slots):
            if s and s not in cand:
                out.append({"code": "SLOT_NOT_CANDIDATE", "slot": i, "bb_id": s})
        return out

    def to_dict(self) -> dict:
        return {"slots": list(self.slots)}

    @classmethod
    def from_dict(cls, d: dict) -> "Hopper":
        return cls((d or {}).get("slots"))


THEME_DARK = "dark"     # dark boxes / light text; active cell inverse
THEME_LIGHT = "light"   # light boxes / dark text; active cell inverse
THEMES = (THEME_DARK, THEME_LIGHT)

# Default bar geometry, normalized 0..1 of the 600x340 overlay frame. A
# horizontal strip in the lower-middle, ABOVE the stock bottom OSD stats row and
# clear of the Mapster map (lower-left) and the RSSI boxes (lower-right).
DEFAULT_GEOMETRY = {"x": 0.08, "y": 0.70, "w": 0.84, "h": 0.085}


class PickerLayout:
    """Bar appearance and read-only legacy normalized placement compatibility.

    The active cell is always rendered inverse (filled box, inverted text); the
    theme chooses which way round the resting cells are. Geometry is historical
    configuration only, not runtime placement; Widget Layout owns authoring.
    """

    def __init__(self, *, cells: int = 3, theme: str = THEME_DARK,
                 geometry: dict | None = None, icon_style: str = "vector",
                 icon_scale: int = 100, visible: bool = True, single_box: bool = False, glyph_only: bool = False):
        c = int(cells)
        if not 2 <= c <= MAX_SLOTS:
            raise PickerError("LAYOUT_BAD_CELLS",
                              f"cells must be 2..{MAX_SLOTS}, got {cells}",
                              {"cells": cells})
        if theme not in THEMES:
            raise PickerError("LAYOUT_BAD_THEME",
                              f"theme must be one of {THEMES}", {"theme": theme})
        if not isinstance(visible, bool):
            raise PickerError("LAYOUT_BAD_VISIBLE", "visible must be true or false")
        if type(single_box) is not bool or type(glyph_only) is not bool:
            raise PickerError("LAYOUT_BAD_OSD", "OSD options must be true or false")
        self.single_box = single_box
        self.glyph_only = glyph_only
        self.visible = visible
        self.cells = c
        self.theme = theme
        # The baked glyph art style ("vector" = the built-in set). Any string is
        # accepted and stored; the on-unit renderer maps an unknown one back to
        # the vector set, so host and device never disagree about validity.
        self.icon_style = str(icon_style or "vector")
        # Icon size as a percent of the default (which sizes the glyph to the
        # cell, not the text). Clamped to the same 25..400 the device enforces,
        # so host and device never disagree about validity.
        try:
            s = int(icon_scale)
        except (TypeError, ValueError):
            s = 100
        self.icon_scale = max(25, min(400, s))
        g = dict(DEFAULT_GEOMETRY if geometry is None else geometry)
        for k in ("x", "y", "w", "h"):
            v = float(g.get(k, DEFAULT_GEOMETRY[k]))
            if not 0.0 <= v <= 1.0:
                raise PickerError("LAYOUT_BAD_GEOMETRY",
                                  f"{k} must be 0..1, got {v}", {k: v})
            g[k] = v
        if g["x"] + g["w"] > 1.0 or g["y"] + g["h"] > 1.0:
            raise PickerError("LAYOUT_OFF_SCREEN",
                              "the bar extends past the frame edge", {"geometry": g})
        self.geometry = {k: g[k] for k in ("x", "y", "w", "h")}

    def to_dict(self) -> dict:
        return {"cells": self.cells, "theme": self.theme,
                "geometry": dict(self.geometry), "icon_style": self.icon_style,
                "icon_scale": self.icon_scale, "visible": self.visible,
                "single_box": self.single_box, "glyph_only": self.glyph_only}

    @classmethod
    def from_dict(cls, d: dict) -> "PickerLayout":
        d = d or {}
        return cls(cells=d.get("cells", 3), theme=d.get("theme", THEME_DARK),
                   geometry=d.get("geometry"), icon_style=d.get("icon_style", "vector"),
                   icon_scale=d.get("icon_scale", 100), visible=d.get("visible", True),
                   single_box=d.get("single_box", False), glyph_only=d.get("glyph_only", False))


class PickerConfig:
    """The persisted Picker configuration."""

    def __init__(self, *, park_enabled: bool = True,
                 ground_only: bool = False, arm_delay_s: float = DEFAULT_ARM_DELAY_S,
                 connect_timeout_s: float = DEFAULT_CONNECT_TIMEOUT_S,
                 acquire_window_s: float = DEFAULT_ACQUIRE_WINDOW_S,
                 poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
                 connect_stable_s: float = DEFAULT_CONNECT_STABLE_S,
                 cooldown_s: float = DEFAULT_COOLDOWN_S,
                 require_target_power: bool = True,
                 firmware_sha: str | None = None,
                 binding: InputBinding | None = None, hopper: Hopper | None = None,
                 layout: PickerLayout | None = None, cell_icons: list | None = None):
        self.park_enabled = bool(park_enabled)
        self.ground_only = bool(ground_only)
        self.arm_delay_s = max(0.0, float(arm_delay_s))
        self.connect_timeout_s = max(0.5, float(connect_timeout_s))
        # The link-verification window is never allowed below the 60 s floor: a
        # generous window is a safe upper bound on acquisition, and a shorter one
        # reproduces the picker's own misclassification bug. (The floor is NOT
        # evidence that the target is ~40 s slow -- see the acquisition-window note
        # above and PICKER_15S_40S_SAME_B_MAX_EFFORT_TRACE.)
        self.acquire_window_s = max(MIN_ACQUIRE_WINDOW_S, float(acquire_window_s))
        self.poll_interval_s = max(0.1, float(poll_interval_s))
        self.connect_stable_s = max(0.0, float(connect_stable_s))
        self.cooldown_s = max(0.0, float(cooldown_s))
        self.require_target_power = bool(require_target_power)
        self.firmware_sha = firmware_sha or None
        self.binding = binding or InputBinding()
        self.hopper = hopper or Hopper()
        # New racks switch without an OSD. from_dict retains legacy visibility.
        self.layout = layout or PickerLayout(visible=False)
        # Optional per-slot glyph (e.g. "skull"), aligned with hopper slots; "" or
        # "-" means no icon. Host metadata only -- the renderer maps an unknown name
        # to no icon. Bounded to the slot count.
        icons = [str(x) for x in (cell_icons or [])][:MAX_SLOTS]
        self.cell_icons = icons

    def icon_at(self, slot: int) -> str:
        """The glyph for a slot, or '-' (none). Never raises."""
        if 0 <= slot < len(self.cell_icons):
            v = self.cell_icons[slot]
            return v if v else "-"
        return "-"

    def to_dict(self) -> dict:
        return {
            "park_enabled": self.park_enabled,
            "ground_only": self.ground_only, "arm_delay_s": self.arm_delay_s,
            "connect_timeout_s": self.connect_timeout_s,
            "acquire_window_s": self.acquire_window_s,
            "poll_interval_s": self.poll_interval_s,
            "connect_stable_s": self.connect_stable_s,
            "cooldown_s": self.cooldown_s,
            "require_target_power": self.require_target_power,
            "firmware_sha": self.firmware_sha,
            "binding": self.binding.to_dict(), "hopper": self.hopper.to_dict(),
            "layout": self.layout.to_dict(), "cell_icons": list(self.cell_icons),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "PickerConfig":
        d = d or {}
        return cls(park_enabled=d.get("park_enabled", True),
                   ground_only=d.get("ground_only", False),
                   arm_delay_s=d.get("arm_delay_s", DEFAULT_ARM_DELAY_S),
                   connect_timeout_s=d.get("connect_timeout_s", DEFAULT_CONNECT_TIMEOUT_S),
                   acquire_window_s=d.get("acquire_window_s", DEFAULT_ACQUIRE_WINDOW_S),
                   poll_interval_s=d.get("poll_interval_s", DEFAULT_POLL_INTERVAL_S),
                   connect_stable_s=d.get("connect_stable_s", DEFAULT_CONNECT_STABLE_S),
                   cooldown_s=d.get("cooldown_s", DEFAULT_COOLDOWN_S),
                   require_target_power=d.get("require_target_power", True),
                   firmware_sha=d.get("firmware_sha"),
                   binding=InputBinding.from_dict(d.get("binding")),
                   hopper=Hopper.from_dict(d.get("hopper")),
                   layout=PickerLayout.from_dict(d.get("layout")),
                   cell_icons=d.get("cell_icons"))








class SwitchGate:
    """Safety state machine around a switch attempt (red-team §4.6 / HARD RULES).

    Enforces, across HTTP calls, the rules the bench overheat incident produced:

      * ONE in-flight attempt -- a second switch while one is running is refused
        (SWITCH_IN_PROGRESS), never queued or run concurrently.
      * NO blind retry -- after ANY terminal outcome (success OR failure) the gate
        locks out further switches for `cooldown_s`. Retrying a failing switch is
        what stranded the link and held both units at max power until they
        overheated; the cooldown makes that structurally impossible.

    Time is injected (`now`) so it is host-testable with no clock. The backend
    holds ONE module-global instance so the lock and cooldown are process-wide.
    """

    def __init__(self):
        self._in_flight = False
        self._cooldown_until = 0.0
        self._last_outcome: str | None = None
        self._last_reason_code: str | None = None
        self._last_reason: str | None = None
        self._lock = threading.Lock()

    def begin(self, now: float, *, cooldown_s: float | None = None) -> dict:
        """Try to take the lock. {"ok": True} or a refusal dict (not acquired).

        Thread-safe: the check-and-set is atomic, so two concurrent HTTP switches
        cannot both acquire.
        """
        with self._lock:
            if self._in_flight:
                return {"ok": False, "code": "SWITCH_IN_PROGRESS",
                        "message": "a switch is already running; wait for it to finish"}
            if now < self._cooldown_until:
                remaining = round(self._cooldown_until - now, 1)
                return {"ok": False, "code": "COOLDOWN_ACTIVE",
                        "message": ("the picker is cooling down after the last "
                                    "switch; do not retry -- diagnose first"),
                        "remaining_s": remaining, "last_outcome": self._last_outcome,
                        "last_reason_code": self._last_reason_code,
                        "last_reason": self._last_reason}
            self._in_flight = True
            return {"ok": True}

    def end(self, now: float, *, outcome: str | None = None,
            reason_code: str | None = None, reason: str | None = None,
            cooldown_s: float = DEFAULT_COOLDOWN_S) -> None:
        """Release the lock and arm the cooldown. Called for EVERY terminal path.

        `reason_code`/`reason` record WHY the last switch failed so the cooldown line can
        state it ("do not retry" is more useful when it says what broke)."""
        with self._lock:
            self._in_flight = False
            self._last_outcome = outcome
            self._last_reason_code = reason_code
            self._last_reason = reason
            self._cooldown_until = now + max(0.0, float(cooldown_s))

    def status(self, now: float) -> dict:
        with self._lock:
            return {"in_flight": self._in_flight,
                    "cooldown_active": now < self._cooldown_until,
                    "cooldown_remaining_s": max(
                        0.0, round(self._cooldown_until - now, 1)),
                    "last_outcome": self._last_outcome,
                    "last_reason_code": self._last_reason_code,
                    "last_reason": self._last_reason}


