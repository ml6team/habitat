"""A sealed measurement's spend, summed inside the grader's zone (design note 103, §7). Pure.

The grader hands out every model endpoint of a sealed request with the request's meter tag
beside the sealed mark; agentgateway records the tag on each call's span in the trace store,
refused and retried calls included. Sealed calls never reach control's usage stream, so the
grader sums the spans that carry the tag per role and model, and only that sum leaves: no
task, episode or session identifier, as note 100 keeps sealed spend.
"""

from collections.abc import Iterable

from habitat_core.gate import MeteredUsage
from habitat_core.meter import UsageRecord, fold


def sealed_usage(records: Iterable[UsageRecord], tag: str) -> tuple[MeteredUsage, ...]:
    """The calls whose span carries `tag`, per role and model, sorted by both. Input tokens
    include their cached part, as an episode's usage counts them; a span read twice counts
    once (`fold`)."""
    metered = fold((r for r in records if r.tag is not None and r.raw_tag == tag), None)
    sums: dict[tuple[str, str], list[int]] = {}
    for row in metered.rows:
        totals = row.totals
        found = sums.setdefault((row.role, row.model or ""), [0, 0, 0, 0, 0])
        counts = (
            totals.calls,
            row.answered,
            totals.uncached_input + totals.cached_input,
            totals.cached_input,
            totals.output,
        )
        for index, value in enumerate(counts):
            found[index] += value
    return tuple(
        MeteredUsage(
            role=role,
            model=model or None,
            calls=calls,
            answered=answered,
            input_tokens=input_tokens,
            cached_input_tokens=cached,
            output_tokens=output,
        )
        for (role, model), (calls, answered, input_tokens, cached, output) in sorted(sums.items())
    )
