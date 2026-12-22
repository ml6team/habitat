"""The policy digest: a department's policy as rules with ids, each citing the policy's
clauses, and the coverage check a person reads before a digest goes into a context (design
note 107 §6). Pure.

A splitter names the policy's clauses deterministically: every heading opens a section, and
every bullet, numbered line or paragraph under it is a clause `<section>.<n>`. A digest passes
when it was written from the current policy text, every clause is cited by a rule or listed as
background, every cited clause exists, and no rule id repeats.
"""

import re
from collections import Counter
from collections.abc import Iterable
from typing import Annotated, Literal

from pydantic import Field

from .canonical import sha256_hex
from .domain import Value

RULE_LIMIT = 60
RULE_TEXT_LIMIT = 300
SLUG_LIMIT = 60
TOP_SECTION = "policy"

RuleId = Annotated[str, Field(pattern=r"^R[1-9][0-9]{0,2}$")]
ClauseId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,59}\.[1-9][0-9]{0,3}$")]
RuleKind = Literal["precondition", "action", "confirmation", "limit", "handoff"]
PolicyHash = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]


class PolicyRule(Value):
    id: RuleId
    kind: RuleKind
    text: Annotated[str, Field(min_length=1, max_length=RULE_TEXT_LIMIT)]
    clauses: tuple[ClauseId, ...] = Field(min_length=1)


class PolicyDigest(Value):
    """A digest of one department's policy. Repeated rule ids load, so the coverage check can
    name them; a context refuses them (design note 107 §1)."""

    policy: PolicyHash
    rules: tuple[PolicyRule, ...] = Field(min_length=1, max_length=RULE_LIMIT)
    background: tuple[ClauseId, ...] = ()


class Clause(Value):
    id: str
    text: str


def policy_digest_of(policy: str) -> str:
    """The digest a digest names its policy text by."""
    return "sha256:" + sha256_hex(policy)


_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(?P<title>.+?)\s*#*\s*$")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?P<text>.*)$")


def _slug(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:SLUG_LIMIT].strip("-")
    return slug or "section"


def _unique(slug: str, used: Counter[str]) -> str:
    used[slug] += 1
    return slug if used[slug] == 1 else f"{slug[: SLUG_LIMIT - 4]}-{used[slug]}"


def policy_clauses(policy: str) -> tuple[Clause, ...]:
    """The policy's clauses in order. A bullet's indented continuation lines and a paragraph's
    lines join their clause; a blank line ends one."""
    used: Counter[str] = Counter()
    section = _unique(TOP_SECTION, used)
    numbered: Counter[str] = Counter()
    clauses: list[tuple[str, list[str]]] = []
    current: list[str] | None = None
    in_bullet = False
    for line in policy.splitlines():
        if not line.strip():
            current, in_bullet = None, False
            continue
        heading = _HEADING.match(line)
        if heading is not None:
            section = _unique(_slug(heading.group("title")), used)
            current, in_bullet = None, False
            continue
        bullet = _BULLET.match(line)
        continues = current is not None and (not in_bullet or line[:1].isspace())
        if bullet is None and continues:
            assert current is not None
            current.append(line.strip())
            continue
        numbered[section] += 1
        current = [(bullet.group("text") if bullet else line).strip()]
        in_bullet = bullet is not None
        clauses.append((f"{section}.{numbered[section]}", current))
    return tuple(Clause(id=cid, text=" ".join(lines)) for cid, lines in clauses)


class Coverage(Value):
    """What keeps a digest from covering its policy: stale (written from another policy text),
    clauses neither cited nor background, cited clauses the policy lacks, repeated rule ids."""

    stale: bool
    uncovered: tuple[str, ...]
    unknown: tuple[str, ...]
    repeated: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not (self.stale or self.uncovered or self.unknown or self.repeated)


def coverage(digest: PolicyDigest, policy: str) -> Coverage:
    clauses = tuple(c.id for c in policy_clauses(policy))
    cited = {clause for rule in digest.rules for clause in rule.clauses}
    named = cited | set(digest.background)
    counts = Counter(rule.id for rule in digest.rules)
    return Coverage(
        stale=digest.policy != policy_digest_of(policy),
        uncovered=tuple(c for c in clauses if c not in named),
        unknown=tuple(sorted(named - set(clauses))),
        repeated=tuple(sorted(rule for rule, n in counts.items() if n > 1)),
    )


def coverage_lines(found: Coverage) -> tuple[str, ...]:
    """The coverage report as a person reads it; one line when the digest passes."""
    if found.passed:
        return ("the digest covers every clause of the current policy",)
    return (
        *(
            ("stale: the digest was written from another version of the policy",)
            if found.stale
            else ()
        ),
        *(f"uncovered clause: {c}" for c in found.uncovered),
        *(f"unknown clause: {c}" for c in found.unknown),
        *(f"repeated rule id: {r}" for r in found.repeated),
    )


def repeated_rules(digests: Iterable[PolicyDigest]) -> tuple[str, ...]:
    """Rule ids that repeat within a digest."""
    return tuple(
        rule
        for digest in digests
        for rule, n in sorted(Counter(r.id for r in digest.rules).items())
        if n > 1
    )


def rules_text(digest: PolicyDigest) -> str:
    """The rules as resolve and the verifier read them: one line per rule."""
    return "\n".join(f"{r.id} [{r.kind}] {r.text}" for r in digest.rules)
