"""Standalone Picker application glue for the self-contained widget.

This is the host-side core the loopback widget server calls. It mirrors the
Picker handlers that live inline in the desktop host (dev_harness.py) but is
self-contained: it owns no device session plumbing. The CONFIG surface works
fully offline (read/validate/persist the local Picker configuration and the
host-side RC/PWM activation projection); operations that genuinely need a
connected receiver (SELECT, APPLY, discovery, runtime status, Claim,
Update+Enroll, receiver-fleet admin) are gated honestly through an optional
`Receiver` adapter. With no receiver wired they report that a receiver is
required rather than inventing device state.

Only the exact BbId is ever stored or resolved toward the picker/RF layer; a
nickname is a host-side display label (frozen naming architecture). Receiver
names never deploy.
"""
from __future__ import annotations

import json
from pathlib import Path

import caddx_picker as cp
import local_settings
import picker_backend as pbackend
import picker_store
import picker_projection as pproj

FLEET_FILENAME = "ascent_picker_fleet.json"
FLEET_SCHEMA = "ascent.picker.fleet.v1"

# Receiver-dependent sentence shown wherever a connected receiver is required but
# none is wired into this standalone widget.
NO_RECEIVER = ("Connect and enroll a receiver in Ascent Control to read live "
               "receiver state, discover bound VTXs, or apply a selection. "
               "The standalone widget configures the Picker offline.")


class Receiver:
    """Adapter interface for a connected receiver.

    The standalone widget ships without one; `widget_server` may inject an
    implementation later. Every method may raise; callers gate on `None`.
    """

    def picker_status(self) -> dict: ...          # runtime state readout
    def read_t2(self) -> dict: ...                # {ok, candidates:[bb_id,...]}
    def picker_config_digest(self) -> str | None: ...
    def compare_and_swap(self, text: str, expected_digest): ...
    def request(self, target: str) -> dict: ...   # one SELECT command
    def deploy(self, body: dict) -> dict: ...      # install the Picker runtime payload


def _fleet_path() -> Path:
    return local_settings.config_root() / FLEET_FILENAME


def fleet_entries() -> list[dict]:
    """Host Fleet entries shaped for the Picker dropdowns, from a local file.

    The desktop host reads these from its nickname store; standalone, an
    operator may supply a synthetic `ascent_picker_fleet.json`
    ({"schema": ..., "entries": [{"bb_id","nickname","kind"}]}). Receiver-kind
    entries are withheld by picker_backend.fleet_options (naming architecture).
    Absent or malformed -> no options (never a fabricated fleet).
    """
    path = _fleet_path()
    if not path.is_file():
        return []
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(doc, dict) or doc.get("schema") != FLEET_SCHEMA:
        return []
    out = []
    for e in doc.get("entries") or []:
        if not isinstance(e, dict):
            continue
        out.append({"bb_id": e.get("bb_id"), "nickname": e.get("nickname"),
                    "kind": e.get("kind") or e.get("identity")})
    return out


def _nick_by_bb() -> dict:
    return {o["bb_id"]: o["nickname"]
            for o in pbackend.fleet_options(fleet_entries())}


def document(receiver: Receiver | None = None, *, host_only: bool = False) -> dict:
    """GET /api/picker -- host config plus (if a receiver is wired) its runtime.

    `host_only=True` serves just the offline config surface, so the page can
    paint before any receiver round trip (mirrors the desktop ?host=1 read).
    """
    doc = pbackend.build_document(
        config=picker_store.load(), candidates=[],
        fleet_entries=fleet_entries(), picker_present=False)
    # Host-authored context only; placement is owned by the desktop Widget Layout.
    doc["placement"] = {"owner": "widget_layout", "state": "unknown",
                        "runtime_observed": False, "physical_display_verified": False}
    doc["rc_source"] = rc_source(receiver)
    runtime, why = _runtime(receiver) if not host_only else (None, None)
    doc["runtime"] = runtime
    doc["runtime_reason"] = why if runtime is None else None
    doc["status"]["picker_present"] = runtime is not None
    doc["switch_gate"] = {"in_flight": bool(runtime and runtime.get("busy"))}
    if not host_only and receiver is not None:
        try:
            doc["config_digest"] = receiver.picker_config_digest()
        except Exception as e:  # noqa: BLE001 - surfaced as a reason, never raised
            doc["config_digest"] = None
            doc["config_digest_reason"] = str(e)
    sel = runtime.get("target") if runtime else None
    nick_by_bb = _nick_by_bb()
    doc["selected_target"] = sel
    doc["selected_target_nickname"] = nick_by_bb.get(sel) if sel else None
    return doc


def _runtime(receiver: Receiver | None):
    if receiver is None:
        return None, NO_RECEIVER
    try:
        return receiver.picker_status(), None
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def save(body, receiver: Receiver | None = None) -> dict:
    """POST /api/picker/save -- validate + persist the config, return the doc."""
    pbackend.validate_and_save(body if isinstance(body, dict) else {})
    return document(receiver)


def ack(body, receiver: Receiver | None = None) -> dict:
    """POST /api/picker/ack -- set the acknowledgement that activates the Picker."""
    cfg = picker_store.load()
    cfg.acknowledged = bool((body or {}).get("acknowledged"))
    picker_store.save(cfg)
    return document(receiver)


def _configured_cells(config=None):
    cfg = config if config is not None else picker_store.load()
    nick = _nick_by_bb()
    out = []
    for i in range(cfg.layout.cells):
        bb = cfg.hopper.bbid_at(i)
        out.append({"bb_id": bb, "nickname": nick.get(bb) if bb else None,
                    "glyph": cfg.icon_at(i)})
    return out


def projection(receiver: Receiver | None = None, *, config=None) -> dict:
    """GET /api/picker/projection -- active-valid projection for the CONNECTED VRX.

    Joins the configured cells with this receiver's T2 candidate set. With no
    receiver (or an unreadable fleet) nothing is active-valid and the projection
    reports receiver.connected=false with a reason -- it never fabricates
    membership from nicknames alone (frozen naming architecture).
    """
    cells = _configured_cells(config)
    if receiver is None:
        p = pproj.build_projection(cells, [])
        p["receiver"] = {"connected": False, "reason": NO_RECEIVER}
        return p
    try:
        result = receiver.read_t2()
    except Exception as e:  # noqa: BLE001
        p = pproj.build_projection(cells, [])
        p["receiver"] = {"connected": False, "reason": str(e)}
        return p
    if not result.get("ok"):
        p = pproj.build_projection(cells, [])
        p["receiver"] = {"connected": False,
                         "reason": result.get("reason") or result.get("error")
                                   or "connect a receiver to validate the fleet"}
        return p
    p = pproj.build_projection(cells, result.get("candidates") or [])
    p["receiver"] = {"connected": True}
    return p


def discover(receiver: Receiver | None = None) -> dict:
    """GET /api/picker/discover -- this receiver's bound VTXs and which is live."""
    doc = {"connected": False, "receiver_configured": receiver is not None,
           "picker_present": False, "reason": None,
           "link": None, "linked_bb_id": None, "candidates": [],
           "fleet_readable": False}
    if receiver is None:
        doc["reason"] = NO_RECEIVER
        return doc
    try:
        doc["runtime"] = receiver.picker_status()
        doc["picker_present"] = True
        doc["connected"] = True
    except Exception as e:  # noqa: BLE001
        doc["reason"] = str(e)
    try:
        fleet = receiver.read_t2()
    except Exception as exc:  # noqa: BLE001
        doc["reason"] = str(exc)
        return doc
    doc["fleet_readable"] = bool(fleet.get("ok"))
    doc["connected"] = doc["connected"] or doc["fleet_readable"]
    cand = fleet.get("candidates", []) if fleet.get("ok") else []
    if not fleet.get("ok"):
        doc["reason"] = fleet.get("reason") or fleet.get("error") or "receiver fleet unreadable"
    nick = _nick_by_bb()
    doc["candidates"] = [{"bb_id": bb, "nickname": nick.get(bb), "linked": False}
                         for bb in cand]
    return doc


def runtime_status(receiver: Receiver | None = None) -> dict:
    """GET /api/picker/runtime -- short read-only runtime state; no config writes."""
    runtime, why = _runtime(receiver)
    selected = runtime.get("target") if runtime else None
    nick = _nick_by_bb()
    return {"runtime": runtime, "runtime_reason": why if runtime is None else None,
            "selected_target": selected,
            "selected_target_nickname": nick.get(selected) if selected else None,
            "switch_gate": {"in_flight": bool(runtime and runtime.get("busy"))}}


def rc_source(receiver: Receiver | None = None) -> dict:
    """RC source identity is a receiver-owned read; unavailable standalone."""
    return {"available": receiver is not None,
            "reason": None if receiver is not None else NO_RECEIVER}


def rc_status(receiver: Receiver | None = None) -> dict:
    """GET /api/picker/rc -- receiver-owned RC state; the host never polls RC."""
    runtime, why = _runtime(receiver)
    return {"ok": runtime is not None, "owner": "receiver", "runtime": runtime,
            "running": runtime is not None,
            "rc_enabled": bool(runtime and runtime.get("rc_enabled")),
            "reason": why}


def rc_control(body, receiver: Receiver | None = None) -> dict:
    """POST /api/picker/rc -- host RC control is superseded by config apply."""
    return {"ok": False, "code": "DEVICE_OWNED",
            "message": "RC selection runs on the receiver from its deployed Picker config"}


def config_apply(body, receiver: Receiver | None = None) -> dict:
    """POST /api/picker/config/apply -- serialize + write the config to the receiver.

    Needs a connected receiver. Standalone, it reports that honestly rather than
    pretending a write happened.
    """
    if receiver is None:
        return {"ok": False, "reason": NO_RECEIVER}
    cfg = picker_store.load()
    rc_enabled = cfg.binding.enabled and cfg.binding.mode == "bands" and cfg.acknowledged
    if cfg.binding.enabled and cfg.binding.mode not in (None, "bands"):
        return {"ok": False,
                "reason": "receiver RC supports evenly divided PWM cells; select Switch mode"}
    p = projection(receiver, config=cfg)
    if not p.get("receiver", {}).get("connected"):
        return {"ok": False, "reason": "receiver fleet unreadable"}
    text = pproj.serialize_config(
        p, hold_ms=(body or {}).get("hold_ms", round(cfg.binding.hold_stable_s * 1000)),
        theme=cfg.layout.theme, icon_style=cfg.layout.icon_style,
        icon_scale=cfg.layout.icon_scale, visible=cfg.layout.visible,
        cooldown_ms=round(getattr(cfg, "cooldown_s", 0) * 1000),
        rc_channel=cfg.binding.channel, rc_enabled=rc_enabled)
    result = receiver.compare_and_swap(text, (body or {}).get("expected_digest"))
    return {"ok": getattr(result, "ok", False), "sha256": getattr(result, "sha256", None)}


def _resolve_target(body: dict, cfg) -> tuple[str | None, dict | None]:
    """Resolve an exact BbId from (precedence) target_bb_id > nickname > slot.

    A nickname resolves host-side through the local fleet and fails closed on an
    unknown or ambiguous name -- a nickname never reaches the picker/RF layer.
    Returns (bb_id, refusal); exactly one is set.
    """
    if body.get("target_bb_id") or body.get("bb_id"):
        try:
            return cp.normalize_bb_id(body.get("target_bb_id") or body.get("bb_id")), None
        except cp.PickerError as e:
            return None, {"code": e.code, "message": e.message}
    if body.get("nickname"):
        want = str(body["nickname"]).strip().lower()
        hits = [o["bb_id"] for o in pbackend.fleet_options(fleet_entries())
                if o["nickname"].strip().lower() == want]
        if len(hits) != 1:
            return None, {"code": "NICKNAME_UNRESOLVED",
                          "message": "that nickname does not resolve to exactly one "
                                     "aircraft VTX (unknown or ambiguous)"}
        return hits[0], None
    try:
        slot = int(body.get("slot"))
    except (TypeError, ValueError):
        return None, {"code": "BAD_SELECTOR",
                      "message": "provide a slot, a nickname, or a target_bb_id"}
    bb = cfg.hopper.bbid_at(slot)
    if not bb:
        return None, {"code": "EMPTY_SLOT", "message": f"slot {slot} has no VTX assigned"}
    return bb, None


def select(body, receiver: Receiver | None = None) -> dict:
    """POST /api/picker/select -- resolve an exact BbId and command one switch.

    The whole resolution + the HARD target-powered confirmation run offline; the
    dispatch itself needs the receiver. A timeout is never retried.
    """
    body = body or {}
    cfg = picker_store.load()
    if not cfg.acknowledged:
        return {"ok": False, "outcome": "refused", "effects": "NONE",
                "refusal": {"code": "NOT_ACKNOWLEDGED",
                            "message": "accept the Picker acknowledgement first"}}
    target, refusal = _resolve_target(body, cfg)
    if refusal is not None:
        return {"ok": False, "outcome": "refused", "effects": "NONE", "refusal": refusal}
    nick = _nick_by_bb().get(target) or body.get("nickname")
    # HARD RULE: a switch to an unpowered target never reacquires and churns state.
    if body.get("target_powered") is not True:
        return {"ok": False, "outcome": "refused", "effects": "NONE",
                "refusal": {"code": "TARGET_POWER_UNCONFIRMED",
                            "message": "confirm the target VTX is powered"}}
    if receiver is None:
        return {"ok": False, "outcome": "receiver_required", "effects": "NONE",
                "reason": NO_RECEIVER, "target": target, "nickname": nick}
    try:
        result = receiver.request(target)
        result["nickname"] = nick
        return result
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "outcome": "runtime_unavailable", "target": target,
                "effects": getattr(e, "effects", "UNKNOWN"),
                "reason_code": getattr(e, "code", "PICKER_OUTCOME_UNKNOWN"),
                "reason": str(e)}


def unload(body, receiver: Receiver | None = None) -> dict:
    if body != {}:
        return {"ok": False, "reason": "PICKER_REQUEST_INVALID", "effects": "NONE"}
    if receiver is None:
        return {"ok": False, "reason": "PICKER_RECEIVER_REQUIRED", "effects": "NONE"}
    if not hasattr(receiver, "unload"):
        return {"ok": False, "reason": "PICKER_UNLOAD_UNAVAILABLE", "effects": "NONE"}
    try:
        return receiver.unload()
    except (ValueError, OSError) as error:
        return {"ok": False, "reason": getattr(error, "code", "PICKER_REMOVAL_UNCONFIRMED"),
                "effects": "POSSIBLE_PARTIAL"}


def removal_status(receiver: Receiver | None = None) -> dict:
    if receiver is None:
        return {"ok": False, "reason": "PICKER_RECEIVER_REQUIRED"}
    if not hasattr(receiver, "removal_status"):
        return {"ok": False, "reason": "PICKER_INSTALLATION_STATUS_UNAVAILABLE"}
    try:
        return receiver.removal_status()
    except (ValueError, OSError):
        return {"ok": False, "reason": "PICKER_INVENTORY_UNVERIFIED"}


def deploy(body, receiver: Receiver | None = None) -> dict:
    """POST /api/picker/deploy -- install the Picker runtime onto the receiver.

    Needs a connected receiver and the hash-pinned receiver binaries staged
    locally (built by receiver/build-max.sh, not committed). With no receiver, or
    with the binaries absent, it reports that honestly rather than claiming a
    deploy happened. The adapter never changes device state before failing on
    missing binaries.
    """
    if receiver is None:
        return {"ok": False, "outcome": "receiver_required", "effects": "NONE",
                "reason": NO_RECEIVER}
    if not hasattr(receiver, "deploy"):
        return {"ok": False, "outcome": "unsupported", "effects": "NONE",
                "reason": "This receiver adapter cannot deploy the Picker runtime."}
    try:
        return receiver.deploy(body or {})
    except Exception as e:  # noqa: BLE001 - surfaced as a typed, honest result
        return {"ok": False, "outcome": getattr(e, "code", "DEPLOY_FAILED"),
                "effects": getattr(e, "effects", "UNKNOWN"),
                "reason": str(e)}


# --- Legacy receiver-fleet / Claim / Update+Enroll: all need a receiver. ---
# Standalone they report the honest gate; the vendored helpers (picker_claim,
# picker_claim_op, widget_picker_maintenance, picker_deploy) are present so an
# injected receiver adapter can drive them without new code.

def _gated(extra: dict | None = None) -> dict:
    out = {"ok": False, "connected": False, "reason": NO_RECEIVER}
    if extra:
        out.update(extra)
    return out


def receiver_fleet_read(receiver: Receiver | None = None) -> dict:
    if receiver is None:
        return _gated({"candidates": []})
    try:
        fleet = receiver.read_t2()
    except Exception as e:  # noqa: BLE001
        return _gated({"candidates": [], "reason": str(e)})
    return {"ok": bool(fleet.get("ok")), "connected": True,
            "candidates": fleet.get("candidates", []),
            "reason": fleet.get("reason") or fleet.get("error")}


def receiver_fleet_export(receiver: Receiver | None = None) -> dict:
    return receiver_fleet_read(receiver)


def receiver_fleet_preview(body, receiver: Receiver | None = None) -> dict:
    """Preview membership changes against the bound receiver with one read."""
    fleet = receiver_fleet_read(receiver)
    if not fleet['ok']:
        return fleet
    mode = body.get('mode') if isinstance(body, dict) else None
    incoming = body.get('bb_ids', []) if isinstance(body, dict) else None
    if mode not in ('replace', 'merge', 'remove', 'clear') or not isinstance(incoming, list):
        return {'ok': False, 'connected': True, 'outcome': 'invalid',
                'reason': 'Select a fleet operation and supply a list of aircraft IDs.'}

    current = []
    requested = []
    conflicts = []
    for raw_ids, normalized in ((fleet['candidates'], current), (incoming, requested)):
        if not isinstance(raw_ids, list):
            return {'ok': False, 'connected': True, 'outcome': 'read_failed',
                    'reason': 'The receiver returned an invalid fleet.'}
        seen = set()
        for raw in raw_ids:
            try:
                identity = cp.normalize_bb_id(raw)
            except cp.PickerError as error:
                conflicts.append({'code': error.code, 'value': raw})
                continue
            if identity in seen:
                conflicts.append({'code': 'DUPLICATE', 'value': identity})
                continue
            seen.add(identity)
            normalized.append(identity)

    current_set, requested_set = set(current), set(requested)
    if mode == 'replace':
        desired = requested
    elif mode == 'merge':
        desired = current + [identity for identity in requested if identity not in current_set]
    elif mode == 'remove':
        desired = [identity for identity in current if identity not in requested_set]
    else:
        desired = []
    maximum = 100
    desired_set = set(desired)
    added = [identity for identity in desired if identity not in current_set]
    removed = [identity for identity in current if identity not in desired_set]
    if len(desired) > maximum:
        conflicts.append({'code': 'OVER_CAPACITY', 'value': len(desired), 'max': maximum})
    return {'ok': not conflicts, 'connected': True, 'outcome': 'preview',
            'already_present': [identity for identity in desired if identity in current_set],
            'add': added, 'remove': removed, 'conflicts': conflicts,
            'current_count': len(current), 'final_count': len(desired),
            'max_candidates': maximum, 'changes': desired != current}


def receiver_fleet_apply(body, receiver: Receiver | None = None) -> dict:
    return _gated()


def claim_start(body, receiver: Receiver | None = None) -> dict:
    return _gated({"outcome": "receiver_required"})


def claim_result(body, receiver: Receiver | None = None) -> dict:
    return _gated({"outcome": "receiver_required"})


def claim_commit(body, receiver: Receiver | None = None) -> dict:
    return _gated({"outcome": "receiver_required"})


def update_enroll_start(body, receiver: Receiver | None = None) -> dict:
    return _gated({"outcome": "receiver_required"})


def update_enroll_result(body, receiver: Receiver | None = None) -> dict:
    return _gated({"outcome": "receiver_required"})


def update_enroll_commit(body, receiver: Receiver | None = None) -> dict:
    return _gated({"outcome": "receiver_required"})


def update_enroll_cancel(body, receiver: Receiver | None = None) -> dict:
    return {"ok": True, "cleared": True}
