"""Orchestration for the Picker no-bind **Claim** operation.

Composes the pure search (`picker_claim.binary_search_claim`) with real device
I/O (`caddx_picker_device.PickerDevice` + `caddx_picker_link`).  Two pieces:

  * ``ClaimProber`` -- turns "load this subset into T1 and tell me if the powered
    aircraft linked" into a ``ProbeOutcome``, applying the conservative 3-state
    classification: only stable ``CONNECT`` is ``LINK``; a whole window of stable
    ``IDLE`` (nothing ever tried to acquire) is ``UNLINK``; anything else -- a
    ``LOCK`` that never settled, transport errors, a timeout mid-acquisition -- is
    ``INCONCLUSIVE`` (never silently an ``UNLINK``).

  * ``run_claim`` -- device-agnostic driver (takes any object exposing
    ``probe(subset)`` / ``restore(full)``), so it is unit-testable with a fake
    prober.  It guarantees, via ``try/finally``, that runtime T1 is restored to
    the intended full candidate set on EVERY exit path -- success, NOT_PRESENT,
    inconclusive abort, cancel, or exception.

T1 recovery capture: the Ground exposes no T1 read, but the *intended* normal T1 is the
full compacted T2 candidate set.  So the recovery is deterministic -- restore by
SETting T1 back to the full candidate list (``prober.restore(candidates)``).

Never touches T2, pair mode, cur_mode, relay, or Sky :4210.  Only ever issues
``BB_SET_CANDIDATE 0x02000004`` (runtime-only) and read-only STATUS polls.
"""
from __future__ import annotations

import time
from contextlib import nullcontext
from typing import Callable, List, Optional, Sequence

import caddx_picker_link as cpl
from picker_claim import (
    ClaimResult,
    ClaimStatus,
    ProbeOutcome,
    binary_search_claim,
)


class ClaimProber:
    """Device-facing probe + T1 control for one receiver.

    `device` is a `caddx_picker_device.PickerDevice` (or anything exposing
    `restore_whitelist(list)->bool` to SET runtime T1, and `read_link()->dict`
    with a 3-state `link_state`).  `sleep`/`clock` are injected for tests.
    """

    def __init__(
        self,
        device,
        *,
        settle_s: float = 1.0,
        acquire_timeout_s: float = 6.0,
        poll_interval_s: float = 0.3,
        stable_samples: int = 3,
        idle_confirm_samples: int = 5,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._dev = device
        self.settle_s = float(settle_s)
        self.acquire_timeout_s = float(acquire_timeout_s)
        self.poll_interval_s = float(poll_interval_s)
        self.stable_samples = int(stable_samples)
        self.idle_confirm_samples = int(idle_confirm_samples)
        self._sleep = sleep
        self._clock = clock

    # -- T1 writes (runtime-only; the ONLY mutation this operation performs) ---
    def _set_t1(self, subset: Sequence[str]) -> bool:
        """SET runtime T1 to exactly `subset`.  True iff the RPC was sent."""
        return bool(self._dev.restore_whitelist(list(subset)))

    def restore(self, full_candidates: Sequence[str]) -> bool:
        """Restore T1 to the intended full candidate set (recovery)."""
        return self._set_t1(full_candidates)

    # -- observation ----------------------------------------------------------
    def observe(self) -> ProbeOutcome:
        """Poll link_state and classify LINK / UNLINK / INCONCLUSIVE.

        Only `CONNECT` x stable_samples is LINK.  A whole window of good IDLE
        reads with no LOCK/CONNECT ever is UNLINK.  Anything else is INCONCLUSIVE.
        """
        t0 = self._clock()
        consec_connect = 0
        good_idle = 0
        reads = 0
        errors = 0
        saw_acquiring = False  # ever saw LOCK or CONNECT
        first = True
        while first or (self._clock() - t0) < self.acquire_timeout_s:
            first = False
            lk = self._dev.read_link() or {}
            reads += 1
            st = lk.get("link_state")
            ok = bool(lk.get("status_ok"))
            if not ok or st is None:
                errors += 1
                consec_connect = 0
            elif st == cpl.LINK_CONNECT:
                saw_acquiring = True
                consec_connect += 1
                if consec_connect >= self.stable_samples:
                    return ProbeOutcome.LINK
            elif st == cpl.LINK_LOCK:
                saw_acquiring = True
                consec_connect = 0
            else:  # LINK_IDLE
                consec_connect = 0
                good_idle += 1
            if (self._clock() - t0) >= self.acquire_timeout_s:
                break
            self._sleep(self.poll_interval_s)

        # Timeout reached. Classify conservatively.
        if saw_acquiring:
            # Started acquiring (LOCK/CONNECT) but never stabilized -> slow/noisy.
            return ProbeOutcome.INCONCLUSIVE
        if errors >= reads:
            # Could not read the link at all -> unknown, never a false UNLINK.
            return ProbeOutcome.INCONCLUSIVE
        if good_idle >= self.idle_confirm_samples:
            # Stable IDLE across the whole window, nothing ever tried to link.
            return ProbeOutcome.UNLINK
        # Not enough confident reads to call it either way.
        return ProbeOutcome.INCONCLUSIVE

    # -- one probe ------------------------------------------------------------
    def probe(self, subset: List[str]) -> ProbeOutcome:
        """SET T1=subset, settle, observe.  A failed SET is INCONCLUSIVE (never a
        false UNLINK)."""
        if not self._set_t1(subset):
            return ProbeOutcome.INCONCLUSIVE
        if self.settle_s > 0:
            self._sleep(self.settle_s)
        return self.observe()


def run_claim(
    candidates: Sequence[str],
    prober,
    *,
    cancel_fn: Optional[Callable[[], bool]] = None,
    max_probe_retries: int = 2,
    gate=None,
    progress: Optional[Callable[[str, dict], None]] = None,
) -> ClaimResult:
    """Run a full Claim: binary-search the candidate set, ALWAYS restore T1.

    `prober` exposes `probe(subset)->ProbeOutcome` and `restore(full)->bool`.
    `gate` is an optional context manager serialising with Picker switching.
    `progress(stage, info)` is an optional sink for operation-state updates.

    T1 restore is guaranteed on every path by try/finally.  A probe raising an
    exception becomes a clean ERROR result (after restore), never an unhandled
    crash that strands T1.
    """
    def _progress(stage: str, **info) -> None:
        if progress:
            try:
                progress(stage, info)
            except Exception:  # noqa: BLE001  -- progress must never break the op
                pass

    cands = list(candidates or [])
    if not cands:
        return ClaimResult(ClaimStatus.ERROR, None, 0, "no candidates to probe")

    ctx = gate if gate is not None else nullcontext()
    with ctx:
        _progress("start", candidate_count=len(cands))
        restored = False
        try:
            result = binary_search_claim(
                cands,
                prober.probe,
                max_probe_retries=max_probe_retries,
                cancel_fn=cancel_fn,
            )
        except Exception as e:  # noqa: BLE001
            result = ClaimResult(
                ClaimStatus.ERROR, None, 0,
                f"probe raised {type(e).__name__}: {e}",
            )
        finally:
            # STRUCTURAL GUARANTEE: restore intended T1 on EVERY exit path.
            try:
                restored = bool(prober.restore(cands))
            except Exception as e:  # noqa: BLE001
                restored = False
                _progress("restore_error", error=f"{type(e).__name__}: {e}")
        result.detail = (result.detail + f" | t1_restored={restored}").strip(" |")
        _progress("done", status=result.status.value, bb_id=result.bb_id,
                  probe_count=result.probe_count, t1_restored=restored)
        return result
