"""Receiver T2 and conservative link/RPC adapter for Claim and enrollment.

Ordinary Picker switching is owned by the VRX runtime. The retired RC4 command
adapter is retained only in tests/reference/picker_device.py and is not shipped.
"""
from __future__ import annotations
import json
import re
import caddx_picker as cp
import caddx_picker_link as cpl
import caddx_relay_qos as rq

RPC_HOST = "127.0.0.1"
RPC_PORT = 50000
RPC_TIMEOUT_S = 2

def _printf_escape(data: bytes) -> str:
    return "".join(f"\\x{b:02x}" for b in data)


def rpc_query_command(frame: bytes) -> str:
    """A shell one-liner: open the device-local usbpack RPC, send `frame`, dump the
    reply as hex. Uses bash /dev/tcp (the same mechanism the proven standby emit
    uses) so no extra tool is required beyond `od`.

    Prints RPC_NO_CONNECT (and nothing else) if the socket cannot be opened, so
    the caller never mistakes a dead transport for an empty/!linked reply.
    """
    esc = _printf_escape(frame)
    return (f"exec 3<>/dev/tcp/{RPC_HOST}/{RPC_PORT} 2>/dev/null "
            f"|| {{ echo RPC_NO_CONNECT; exit 0; }}; "
            f"printf '{esc}' >&3; timeout {RPC_TIMEOUT_S} od -An -tx1 <&3; "
            f"exec 3<&-")


def parse_hex_reply(text: str) -> bytes:
    """Decode the `od -An -tx1` hex dump back to bytes. Empty on no/failed reply."""
    if not text or "RPC_NO_CONNECT" in text:
        return b""
    hexchars = "".join(text.split())
    if len(hexchars) % 2:
        hexchars = hexchars[:-1]
    try:
        return bytes.fromhex(hexchars)
    except ValueError:
        return b""


def read_candidates_command() -> str:
    return "cat /factory/user_cfg.json 2>/dev/null || echo '{}'"


def parse_user_cfg_candidates(text: str) -> list[str]:
    """Extract candidate BbIds from /factory/user_cfg.json.

    Fields are `bb_mac_addr_0..N` as arrays of 0x-prefixed byte strings, e.g.
    ["0xA5","0xFE","0xDA","0xEA"] -> the canonical colon-hex BbId. Sentinels are dropped.
    """
    try:
        doc = json.loads(text or "{}")
    except (ValueError, TypeError):
        return []
    out: list[str] = []
    for key in sorted(k for k in doc if re.fullmatch(r"bb_mac_addr(_\d+)?", k)):
        val = doc.get(key)
        if not isinstance(val, list) or len(val) != 4:
            continue
        try:
            parts = [int(str(b), 16) & 0xFF for b in val]
        except (ValueError, TypeError):
            continue
        raw = ":".join(f"{p:02X}" for p in parts)
        try:
            bb = cp.normalize_bb_id(raw)        # drops the two sentinels
        except cp.PickerError:
            continue
        if bb not in out:
            out.append(bb)
    return out



class PickerDevice:
    """Bind read/Claim recovery operations to a selected receiver transport."""

    def __init__(self, run_remote, *, read_candidates=None):
        # run_remote(cmd: str) -> str (stdout). Supplied by the backend, built on
        # svcmode.SshTransport for the correlated device.
        self._run = run_remote
        self._read_candidates = read_candidates


    def candidates(self) -> list[str]:
        return parse_user_cfg_candidates(self._read_candidates() if self._read_candidates else self._run(read_candidates_command()))


    def _rpc_call(self, cmd: int, meta1: int, payload: bytes, expected: int) -> bytes:
        """One usbpack RPC round trip over the device, returning the reply payload.
        Raises on no reply so GroundLink reports the read as unknown (never a false
        link verdict)."""
        frame = rq.build_frame(cmd, payload or b"", meta1=meta1)
        out = self._run(rpc_query_command(frame)) or ""
        raw = parse_hex_reply(out)
        return rq.parse_frame(raw)        # raises RelayQosError if no valid frame


    def read_link(self) -> dict:
        """Authoritative 3-state LINK STATE + an ADVISORY current-peer BbId.

        The link_state drives switch success/failure; the peer BbId (pair peer_mac,
        NOT peer_field) is empty on a normal link and is advisory only -- the switch
        verifies identity by a stable CONNECT on a target-narrowed T1. Never raises.
        """
        return cpl.GroundLink(self._rpc_call).read_link()


    def restore_whitelist(self, candidates) -> bool:
        """Recovery ONLY: re-widen the candidate list so a stranded receiver can
        re-acquire. Best-effort -- returns False if the RPC could not be sent."""
        if not candidates:
            return False
        frame = cpl.candidate_set_frame(candidates)
        out = self._run(rpc_query_command(frame)) or ""
        return "RPC_NO_CONNECT" not in out

