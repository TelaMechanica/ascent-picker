"""Pure search core for the Picker no-bind **Claim** operation.

`claim_existing_aircraft` resolves *which Ground T2 candidate BBID* is the single
powered aircraft, with NO bind and NO pair mode, by binary-searching candidate
SUBSETS loaded into runtime T1 (`BB_SET_CANDIDATE 0x02000004`) and observing the
link result (`link_state == CONNECT`). This module is **pure**: it drives the
search given a `probe` callback and performs no I/O, so the whole decision tree
(including the reliability rules) is unit-testable without hardware.

Identity states (docs/PICKER_BBID_CAPTURE_DESIGN_2026-10-15.md):
  * ``mapped``             - BBID <-> nickname known host-side.
  * ``unmapped_candidate`` - BBID is in T2 but not yet mapped.  Claim maps it.
  * ``new_unknown``        - BBID absent from T2.  Claim CANNOT find it; only the
                             pair helper can learn it.

Claim only ever returns a BBID that is **already in T2** (mapped or
unmapped_candidate).  A powered VTX whose BBID is not in T2 resolves to
``NOT_PRESENT`` (it never links to any subset).

CRITICAL reliability rule (load-bearing):
  A timeout / transient / ambiguous observation is ``INCONCLUSIVE`` -- it is
  **never** silently scored as ``UNLINK``.  One false negative would eliminate
  the correct candidate and poison the entire binary search.  An inconclusive
  probe is retried; if it stays inconclusive the whole operation aborts
  (``INCONCLUSIVE_ABORT``) rather than returning a wrong BBID.

Live-closed negatives this module must NOT resurrect (2026-10-15): STATUS
[254:258] as identity, slot->candidate-position mapping, pair-GET
``current_linked_bbid``/passive pair-GET, ``EVENT_BB_LINK`` as identity, and
``"#####bb connect success, mac="`` as passive identity.  Claim identifies purely
by SUBSET MEMBERSHIP via the link byte, not by reading any peer id.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence


class ProbeOutcome(enum.Enum):
    """Result of loading one candidate subset into T1 and observing the link."""
    LINK = "link"                  # stable CONNECT -> the powered VTX is in this subset
    UNLINK = "unlink"              # stable not-linked -> powered VTX is NOT in this subset
    INCONCLUSIVE = "inconclusive"  # timeout / LOCK churn / transport error -> unknown


class ClaimStatus(enum.Enum):
    RESOLVED = "resolved"                       # exactly one in-T2 BBID identified
    NOT_PRESENT = "not_present"                 # powered VTX's BBID is not in the candidate set
    INCONCLUSIVE_ABORT = "inconclusive_abort"   # a probe stayed inconclusive past retries
    CANCELLED = "cancelled"                     # caller cancelled between probes
    ERROR = "error"                             # bad input or probe raised


@dataclass
class ClaimResult:
    status: ClaimStatus
    bb_id: Optional[str] = None
    probe_count: int = 0
    detail: str = ""
    trace: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status is ClaimStatus.RESOLVED


# A probe callback: given a subset of BBIDs, SET runtime T1 to exactly that subset,
# observe the link, and return a ProbeOutcome.  Any retry of the SAME subset on an
# INCONCLUSIVE result is handled here, inside the search, by calling it again.
ProbeFn = Callable[[List[str]], ProbeOutcome]
CancelFn = Optional[Callable[[], bool]]


def _dedupe(candidates: Sequence[str]) -> List[str]:
    out: List[str] = []
    seen = set()
    for c in candidates or []:
        key = str(c).upper()
        if key in seen:
            continue
        seen.add(key)
        out.append(str(c))
    return out


def binary_search_claim(
    candidates: Sequence[str],
    probe_fn: ProbeFn,
    *,
    max_probe_retries: int = 2,
    confirm_singleton: bool = True,
    precheck_full_set: bool = True,
    cancel_fn: CancelFn = None,
) -> ClaimResult:
    """Resolve which T2 candidate is the single powered aircraft.

    `probe_fn(subset)` must SET T1=subset, observe, and return a ProbeOutcome.
    Exceptions raised by `probe_fn` propagate to the caller (the orchestration's
    try/finally restores T1); this function never swallows them.

    Returns a ClaimResult.  ``probe_count`` is the number of probe *attempts*
    (including retries).  ``trace`` is a human log of every probe.

    Probe budget (robustness over minimal probes, by design): roughly
    ``log2(N) + 2`` distinct probes -- one full-set pre-check (clean NOT_PRESENT
    detection) and one singleton confirmation (guards a mid-search misroute) --
    plus any INCONCLUSIVE retries.
    """
    cands = _dedupe(candidates)
    trace: List[str] = []
    state = {"count": 0}

    if not cands:
        return ClaimResult(ClaimStatus.ERROR, None, 0, "no candidates to probe", trace)

    def _cancelled() -> bool:
        return bool(cancel_fn and cancel_fn())

    def _probe(subset: List[str]) -> ProbeOutcome:
        """Probe one subset, retrying ONLY on INCONCLUSIVE (never re-scoring)."""
        last = ProbeOutcome.INCONCLUSIVE
        for attempt in range(max_probe_retries + 1):
            if _cancelled():
                return ProbeOutcome.INCONCLUSIVE  # caller checks cancel separately
            state["count"] += 1
            last = probe_fn(list(subset))
            trace.append(
                f"probe {subset} -> {last.value} (attempt {attempt + 1}/{max_probe_retries + 1})"
            )
            if last in (ProbeOutcome.LINK, ProbeOutcome.UNLINK):
                return last
        return ProbeOutcome.INCONCLUSIVE

    def _abort_inconclusive(where: str) -> ClaimResult:
        return ClaimResult(
            ClaimStatus.INCONCLUSIVE_ABORT, None, state["count"],
            f"probe stayed INCONCLUSIVE after {max_probe_retries} retries at {where}; "
            f"aborting rather than eliminating a candidate", trace,
        )

    # --- Step 0: full-set pre-check -> clean NOT_PRESENT detection ------------
    if precheck_full_set:
        if _cancelled():
            return ClaimResult(ClaimStatus.CANCELLED, None, state["count"], "cancelled", trace)
        full = _probe(cands)
        if _cancelled():
            return ClaimResult(ClaimStatus.CANCELLED, None, state["count"], "cancelled", trace)
        if full is ProbeOutcome.INCONCLUSIVE:
            return _abort_inconclusive("full-set precheck")
        if full is ProbeOutcome.UNLINK:
            return ClaimResult(
                ClaimStatus.NOT_PRESENT, None, state["count"],
                "powered aircraft did not link to the full candidate set -- its BBID "
                "is not in T2 (new_unknown) or no single aircraft is powered/linking",
                trace,
            )
        # LINK -> the powered VTX's BBID is somewhere in `cands`; narrow it.

    # --- Binary search over the candidate set --------------------------------
    pool = list(cands)
    while len(pool) > 1:
        if _cancelled():
            return ClaimResult(ClaimStatus.CANCELLED, None, state["count"], "cancelled", trace)
        mid = len(pool) // 2
        left, right = pool[:mid], pool[mid:]
        out = _probe(left)
        if _cancelled():
            return ClaimResult(ClaimStatus.CANCELLED, None, state["count"], "cancelled", trace)
        if out is ProbeOutcome.INCONCLUSIVE:
            return _abort_inconclusive(f"split {left}|{right}")
        pool = left if out is ProbeOutcome.LINK else right

    # exactly one candidate remains
    winner = pool[0]

    # --- Singleton confirmation: guard a mid-search misroute -----------------
    if confirm_singleton:
        if _cancelled():
            return ClaimResult(ClaimStatus.CANCELLED, None, state["count"], "cancelled", trace)
        out = _probe([winner])
        if out is ProbeOutcome.INCONCLUSIVE:
            return _abort_inconclusive(f"singleton confirm {winner}")
        if out is ProbeOutcome.UNLINK:
            # The narrowed singleton did NOT link -> the search is inconsistent
            # (noise mid-search, or the aircraft dropped). Never return it.
            return ClaimResult(
                ClaimStatus.INCONCLUSIVE_ABORT, None, state["count"],
                f"singleton {winner} failed its confirmation probe; aborting without "
                f"returning a possibly-wrong BBID", trace,
            )

    return ClaimResult(ClaimStatus.RESOLVED, winner, state["count"],
                       f"resolved powered aircraft to {winner}", trace)
