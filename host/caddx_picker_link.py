"""Authoritative VTX link-state reader for the Picker (host-side).

WHY THIS EXISTS
---------------
The frozen RC4 picker binary's `[RF REACQUIRED]` / `[NO REACQUISITION]` line is
NOT a reliable success/failure signal. The red team proved it is an
*observation-timeout*: the picker watches the status link byte as a 2-state
value (linked / not) for a short window (default ~30 s) and prints
`[NO REACQUISITION]` the moment "stable LINKED" is not reached -- even when the
target in fact acquires a few seconds later. On the live bench the picker
misclassified both slow-target acquisitions (`PICKER_STANDBY_19_2_14_RED_TEAM.md`
§1.1, §2 Tier 1). It also never checks *which* peer it landed on.

So Ascent Control must drive switch success/failure from the REAL link state,
read from the authoritative source, not from the picker's verdict:

  * link state is a 3-state enum -- IDLE / LOCK / CONNECT -- read from the Ground
    STATUS ioctl (`0x01000000`) link byte at offset 252. LOCK means "still
    acquiring, keep waiting"; only CONNECT is done. The picker collapses LOCK and
    IDLE into "not linked", which is exactly how it misses a slow acquisition.
  * the currently-linked peer BbId comes from STATUS `rt_sbmp` (runtime slot
    bitmap, offset 5) selecting the slot, then the pair-GET ioctl
    (`0x01000001`) `peer_mac[slot]` (array of 4-byte macs at offset 1). This is
    NOT `peer_field` / the STATUS peer bytes at offset 254, which read garbage
    (0x66..) on this platform and are disproven (CLAUDE.md, PICKER_STATE.md).

    IMPORTANT (red-team 2026-10-15): the pair-GET `peer_mac` is itself empty on a
    *normal* (non-pair) link on this platform -- it is populated in pair mode, not
    during ordinary following. So `current_linked_bbid()` returns None on a normal
    link and is NOT a reliable normal-link identity source. The Picker switch no
    longer depends on it: it verifies a landing by a STABLE CONNECT on a
    target-only-narrowed T1 (historical model: tests/reference/picker_model.py). peer_mac here is
    retained as an ADVISORY signal -- when it *is* populated it catches a
    wrong-peer landing; when None the switch falls back to the narrow+CONNECT
    proof. Do not reintroduce a hard dependency on reading the peer back.

TRANSPORT (shared, proven)
--------------------------
The wire is the AR8030 `usbpack` RPC on TCP/50000 -- the SAME framing the proven
Ground STATUS read and `caddx_relay_qos` use. We reuse `caddx_relay_qos.build_frame`
/ `parse_frame` verbatim so there is one framing implementation, not two.

EVIDENCE TIER (read before trusting the numbers)
------------------------------------------------
  * TRANSPORT + STATUS offsets 252/253/5/4/6: CONFIRMED -- byte-identical to the
    proven Ground STATUS path (`caddx_relay_qos`, `caddx_read_bundle.bb_rpc_status`).
  * The 3-state enum value mapping (0=IDLE, 1=LOCK, 2=CONNECT) is SUPPORTED
    cross-build (sibling Ground `1abc7067`), NOT yet PROVEN on the live stripped
    `313102f1`. CLAUDE.md records only 0=UNLINKED / 2=LINKED for certain; the
    LOCK=1 middle state is the cross-build enum. We fail SAFE around it: any value
    that is not CONNECT is treated as "keep waiting", never as success.
  * The pair-GET layout (slot_bmp@0, peer_mac[8]@1) is SUPPORTED cross-build, BUT
    its content is empty on a normal link (live-disproven as a normal-link identity
    source, 2026-10-15). `current_linked_bbid()` is ADVISORY only -- authoritative
    switch verification is the stable-CONNECT-on-target-narrowed-T1 proof in
    run_park_switch, which needs no peer read.

This module opens no socket during a test: all device I/O is the injected
`rpc_call` seam, so the parsers and `current_linked_bbid` are pure and host-tested.
"""
from __future__ import annotations

from typing import Callable, Optional

import caddx_picker as cp
import caddx_relay_qos as rq

SCHEMA = "ascent.picker_link.v1"

# usbpack RPC ioctl commands (GET side only here).
BB_GET_STATUS = 0x01000000
BB_GET_PAIR = 0x01000001
# Candidate-list SET, used ONLY as a documented recovery (restore full whitelist).
# 402-byte payload = [flags u8][count u8][<=100 x 4B mac]. Red-team Tier 1 [PROVEN].
BB_SET_CANDIDATE = 0x02000004
CANDIDATE_MAX = 100
CANDIDATE_PAYLOAD_LEN = 2 + CANDIDATE_MAX * 4

# 3-state link enum. Only CONNECT is "done"; everything else keeps the window open.
LINK_IDLE = 0
LINK_LOCK = 1
LINK_CONNECT = 2
_LINK_NAMES = {LINK_IDLE: "IDLE", LINK_LOCK: "LOCK", LINK_CONNECT: "CONNECT"}

# STATUS struct offsets (CONFIRMED, shared with caddx_relay_qos.decode_qos).
_ST_CFG_SBMP = 0x04
_ST_RT_SBMP = 0x05
_ST_LOCAL_MAC = 0x06        # 4 bytes
_ST_LINK_STATE = 0xFC       # 252
_ST_RX_MCS = 0xFD           # 253
_ST_PEER_MAC = 0xFE         # 254 -- DIAGNOSTIC ONLY, disproven (reads garbage)
_ST_MIN_LEN = 0x102         # need through the peer bytes to decode fully

# pair struct offsets (SUPPORTED cross-build): slot_bmp@0, then 8 x 4-byte macs.
_PAIR_SLOT_BMP = 0x00
_PAIR_MAC0 = 0x01
_PAIR_SLOTS = 8
_PAIR_MIN_LEN = _PAIR_MAC0 + _PAIR_SLOTS * 4   # 33


def link_state_name(state) -> str:
    """Human name for a link-state value, or 'UNKNOWN(n)' / 'NONE'."""
    if state is None:
        return "NONE"
    return _LINK_NAMES.get(int(state), f"UNKNOWN({state})")


def _mac4_or_none(raw: bytes) -> Optional[str]:
    """Canonical colon-hex BbId, or None for a sentinel / un-parseable mac."""
    if len(raw) != 4:
        return None
    try:
        return cp.normalize_bb_id(":".join(f"{b:02X}" for b in raw))
    except cp.PickerError:
        return None   # drops the 00..00 / FF..FF sentinels and anything invalid


def slot_from_sbmp(sbmp) -> Optional[int]:
    """The lowest set bit of a runtime/slot bitmap -- the active slot -- or None."""
    try:
        v = int(sbmp)
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None
    slot = 0
    while not (v & 1):
        v >>= 1
        slot += 1
    return slot


def parse_status(payload: bytes) -> dict:
    """Decode the STATUS (0x01000000) reply. Never raises; flags a short payload.

    `status_peer_mac` is returned ONLY for diagnostics and is explicitly flagged
    non-authoritative -- never use it to decide identity (use pair peer_mac).
    """
    out = {
        "ok": False, "payload_length": len(payload or b""),
        "link_state": None, "rt_sbmp": None, "cfg_sbmp": None,
        "local_bb_id": None, "rx_mcs_raw": None,
        "status_peer_mac": None, "status_peer_authoritative": False,
    }
    p = payload or b""
    if len(p) < _ST_MIN_LEN:
        out["decode_error"] = f"short STATUS payload ({len(p)}<{_ST_MIN_LEN})"
        return out
    out["ok"] = True
    out["link_state"] = p[_ST_LINK_STATE]
    out["rt_sbmp"] = p[_ST_RT_SBMP]
    out["cfg_sbmp"] = p[_ST_CFG_SBMP]
    out["rx_mcs_raw"] = p[_ST_RX_MCS]
    out["local_bb_id"] = _mac4_or_none(p[_ST_LOCAL_MAC:_ST_LOCAL_MAC + 4])
    out["status_peer_mac"] = _mac4_or_none(p[_ST_PEER_MAC:_ST_PEER_MAC + 4])
    return out


def parse_pair(payload: bytes) -> dict:
    """Decode the pair-GET (0x01000001) reply: slot bitmap + per-slot peer macs."""
    out = {"ok": False, "payload_length": len(payload or b""),
           "slot_bmp": None, "peer_macs": []}
    p = payload or b""
    if len(p) < _PAIR_MIN_LEN:
        out["decode_error"] = f"short pair payload ({len(p)}<{_PAIR_MIN_LEN})"
        return out
    out["ok"] = True
    out["slot_bmp"] = p[_PAIR_SLOT_BMP]
    macs = []
    for i in range(_PAIR_SLOTS):
        off = _PAIR_MAC0 + i * 4
        macs.append(_mac4_or_none(p[off:off + 4]))
    out["peer_macs"] = macs
    return out


def current_linked_bbid(status: dict, pair: dict) -> Optional[str]:
    """The BbId of the peer the receiver is linked to NOW, or None. ADVISORY.

    The active slot comes from the STATUS runtime slot bitmap (falling back to the
    pair slot bitmap), and the identity from pair `peer_mac[slot]` (NOT peer_field).
    Returns None if nothing is linked, the slot's mac is a sentinel, OR -- the
    common case -- the link is a normal (non-pair) follow, where peer_mac is empty.
    Because of that last case this is NOT a reliable normal-link identity source
    (live-disproven 2026-10-15); treat a non-None result as a useful wrong-peer
    check, and None as "unknown", never as "not linked". The switch's success proof
    is stable CONNECT on a target-narrowed T1, not this value.
    """
    status = status or {}
    pair = pair or {}
    macs = pair.get("peer_macs") or []
    slot = slot_from_sbmp(status.get("rt_sbmp"))
    if slot is None:
        slot = slot_from_sbmp(pair.get("slot_bmp"))
    if slot is None or slot >= len(macs):
        return None
    return macs[slot]


def candidate_set_frame(candidates) -> bytes:
    """Build the candidate-list SET frame used ONLY to restore the full whitelist.

    This is a recovery write (never a selector, never in a loop): after a target
    fails to reacquire, re-widening the whitelist lets the receiver re-link
    *something* rather than stranding both drones. The payload shape is the
    picker's own (402 B [flags][count][macs]); we emit it on the same RPC the
    picker uses. SUPPORTED cross-build -- bench-validate before trusting.
    """
    macs = []
    seen = set()
    for c in candidates or []:
        try:
            bb = cp.normalize_bb_id(c)
        except cp.PickerError:
            continue
        if bb in seen:
            continue
        seen.add(bb)
        macs.append(bytes(int(x, 16) for x in bb.split(":")))
        if len(macs) >= CANDIDATE_MAX:
            break
    body = bytearray(CANDIDATE_PAYLOAD_LEN)
    body[0] = 0x00                 # flags (unused here)
    body[1] = len(macs) & 0xFF     # count
    off = 2
    for m in macs:
        body[off:off + 4] = m
        off += 4
    return rq.build_frame(BB_SET_CANDIDATE, bytes(body))


class GroundLink:
    """Authoritative link read over the usbpack RPC, with injected transport.

    `rpc_call(cmd, meta1, payload, expected_len) -> bytes` performs one RPC round
    trip and returns the reply PAYLOAD (post-framing). It is injected so this
    class opens no socket in a test. On this bench the backend wires it to the
    device over the Service-Mode transport (see caddx_picker_device).
    """

    def __init__(self, rpc_call: Callable, *, work_id: int = 0):
        self._rpc = rpc_call
        self.work_id = int(work_id)

    def read_status(self) -> dict:
        try:
            payload = self._rpc(BB_GET_STATUS, self.work_id, b"\x00\x00", 300)
        except Exception as e:                                   # noqa: BLE001
            return {"ok": False, "link_state": None, "rt_sbmp": None,
                    "local_bb_id": None, "error": f"{type(e).__name__}: {e}"}
        return parse_status(payload or b"")

    def read_pair(self) -> dict:
        try:
            payload = self._rpc(BB_GET_PAIR, self.work_id, b"\x00\x00", 300)
        except Exception as e:                                   # noqa: BLE001
            return {"ok": False, "slot_bmp": None, "peer_macs": [],
                    "error": f"{type(e).__name__}: {e}"}
        return parse_pair(payload or b"")

    def read_link(self) -> dict:
        """The one call the orchestrator consumes: {link_state, linked_bb_id}.

        link_state is the raw 3-state value (0/1/2) or None if STATUS did not
        answer. linked_bb_id is the authoritative current peer (pair peer_mac),
        or None. Never raises -- a failed read is reported as unknown so the
        switch window keeps waiting rather than falsely succeeding or failing.
        """
        status = self.read_status()
        pair = self.read_pair()
        linked = current_linked_bbid(status, pair)
        return {
            "link_state": status.get("link_state"),
            "link_state_name": link_state_name(status.get("link_state")),
            "linked_bb_id": linked,
            "local_bb_id": status.get("local_bb_id"),
            "status_ok": bool(status.get("ok")),
            "pair_ok": bool(pair.get("ok")),
            "status_error": status.get("error"),
            "pair_error": pair.get("error"),
        }


def describe() -> dict:
    return {
        "schema": SCHEMA,
        "feature": "Authoritative VTX link state (3-state) + current-peer identity",
        "transport": f"AR8030 usbpack RPC, TCP/{rq.RELAY_RPC_PORT}",
        "link_states": _LINK_NAMES,
        "identity_source": ("switch verified by stable CONNECT on target-narrowed T1; "
                            "pair peer_mac is ADVISORY (empty on a normal link)"),
        "confidence": {
            "transport": "CONFIRMED -- byte-identical to the proven Ground STATUS read",
            "status_offsets": "CONFIRMED (252/253/5/4/6)",
            "link_enum_lock_state": "SUPPORTED cross-build; fail-safe (non-CONNECT=wait)",
            "pair_peer_mac_layout": ("SUPPORTED cross-build; content empty on a normal "
                                     "link -- live-disproven as a normal-link identity "
                                     "source (advisory only)"),
        },
    }


def selftest() -> dict:
    # Synthetic BbIds built at runtime so no device-address-shaped literal appears.
    def _bb(*octets):
        return ":".join(f"{o:02X}" for o in octets)
    local = (0xAA, 0xBB, 0xCC, 0xDD)
    peer = (0xE6, 0xD0, 0xA0, 0xAC)
    other = (0xA5, 0xFE, 0xDA, 0xEA)
    # STATUS decode at the real offsets.
    st = bytearray(300)
    st[_ST_CFG_SBMP] = 0x03
    st[_ST_RT_SBMP] = 0x02            # slot 1 is live
    st[_ST_LOCAL_MAC:_ST_LOCAL_MAC + 4] = bytes(local)
    st[_ST_LINK_STATE] = LINK_CONNECT
    st[_ST_PEER_MAC:_ST_PEER_MAC + 4] = bytes([0x66, 0x66, 0x66, 0x66])  # garbage
    sd = parse_status(bytes(st))
    assert sd["link_state"] == LINK_CONNECT and sd["rt_sbmp"] == 0x02, sd
    assert sd["local_bb_id"] == _bb(*local), sd

    # pair decode: slot 1 -> a real mac.
    pr = bytearray(_PAIR_MIN_LEN)
    pr[_PAIR_SLOT_BMP] = 0x02
    pr[_PAIR_MAC0 + 4:_PAIR_MAC0 + 8] = bytes(peer)  # slot 1
    pd = parse_pair(bytes(pr))
    assert pd["peer_macs"][1] == _bb(*peer), pd

    # identity uses rt_sbmp to pick slot 1, NOT the garbage status peer bytes.
    assert current_linked_bbid(sd, pd) == _bb(*peer)

    # slot bitmap helper.
    assert slot_from_sbmp(0x01) == 0 and slot_from_sbmp(0x04) == 2
    assert slot_from_sbmp(0) is None and slot_from_sbmp(None) is None

    # candidate-set frame round-trips through the shared framing.
    fr = candidate_set_frame([_bb(*other), _bb(*peer)])
    body = rq.parse_frame(fr)
    assert len(body) == CANDIDATE_PAYLOAD_LEN and body[1] == 2, len(body)
    assert body[2:6] == bytes(other), body[2:6]

    # GroundLink with a mocked transport (no socket).
    def fake_rpc(cmd, meta1, payload, expected):
        return bytes(st) if cmd == BB_GET_STATUS else bytes(pr)
    gl = GroundLink(fake_rpc)
    lk = gl.read_link()
    assert lk["link_state"] == LINK_CONNECT and lk["linked_bb_id"] == _bb(*peer), lk
    return {"ok": True}


if __name__ == "__main__":
    import json
    print(json.dumps(selftest()))
    print(json.dumps(describe(), indent=2))
