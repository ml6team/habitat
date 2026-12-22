"""Who checks each kind of step at the baseline condition and now (design note 150 §6): two
runs' verification maps side by side. Pure. The map decides nothing in a loop, and no learner
reads it (note 145 §3)."""

from habitat_core.verification_types import VerificationMap, VerificationRow

from habitat_control.core.workbench.types import VerificationChange, VerificationChangeRow

_KIND_WORDS = {"hand_over": "A hand-over to a person", "final_reply": "The reply that ends it"}


def _title(row: VerificationRow) -> str:
    return row.title or row.tool or _KIND_WORDS.get(row.kind, row.kind.replace("_", " "))


def verification_change(
    baseline: VerificationMap | None, now: VerificationMap | None
) -> VerificationChange | None:
    """A row per department and decision of either map, with its check at the baseline
    condition and now; a row is changed when both maps hold it and their checks differ. None
    with no map at all."""
    if baseline is None and now is None:
        return None
    before = {(r.department, r.kind, r.tool): r for r in (baseline.rows if baseline else ())}
    after = {(r.department, r.kind, r.tool): r for r in (now.rows if now else ())}
    rows: list[VerificationChangeRow] = []
    for key in dict.fromkeys((*before, *after)):
        old, new = before.get(key), after.get(key)
        shown = new or old
        assert shown is not None
        rows.append(
            VerificationChangeRow(
                department=shown.department,
                kind=shown.kind,
                title=_title(shown),
                check_baseline=old.recommendation if old is not None else None,
                check_now=new.recommendation if new is not None else None,
                changed=old is not None
                and new is not None
                and old.recommendation != new.recommendation,
            )
        )
    return VerificationChange(
        baseline_run=baseline.run if baseline is not None else None,
        now_run=now.run if now is not None else None,
        rows=tuple(rows),
    )
