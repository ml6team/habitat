# habitat-pack-library

A second environment pack: the front desk of a fictional lending library (design note 019). It exists to prove that Habitat's pack protocols are not shaped by τ-bench, so it differs from the τ pack in every part and runs through the same runtime, rollout and grader code.

| | τ pack | This pack |
|---|---|---|
| State | Pydantic databases | A SQLite database; the state is canonical JSON of its tables |
| Tools | τ toolkit methods | One MCP server (`habitat_pack_library.server`) whose tools run SQL |
| Customer | An LLM simulator | A `replay` counterpart: each task's scripted lines |
| Grading | τ's evaluators | `DB` (digest against gold) and `SQL_ASSERTION` (per-task queries) |
| Splits | τ's | Native: 21 train, 11 test |

## Tools

| Side | Tool | Kind | Arguments |
|---|---|---|---|
| agent | `find_member` | read | `query` |
| agent | `get_loans` | read | `member_id` |
| agent | `search_catalogue` | read | `query` |
| agent | `renew_loan` | write | `member_id`, `loan_id` |
| agent | `place_hold` | write | `member_id`, `book_id` |
| agent | `cancel_hold` | write | `member_id`, `hold_id` |
| agent | `waive_fee` | write | `member_id`, `fee_id` |
| agent | `transfer_to_librarian` | write | `member_id`, `summary` |
| customer | `read_library_card` | read | none |

The tools are defined once, on the MCP server. The pack lists them through an in-process MCP client (kind from the read-only hint, side from `_meta["habitat/side"]`) and runs every step as an MCP call on a private in-memory copy of the state. A refusal, an unknown tool or a tool called from the wrong side is an error result and leaves the digest unchanged.

**Policy** (`pack.policy()`): a loan may be renewed twice, and not while another member holds the book; at most three active holds per member; a fee under 5.00 euro may be waived once per member per calendar year; anything else goes to a librarian. "Today" is fixed in the data (12 March 2026), so every run is deterministic.

## Tasks

32 tasks, 21 train and 11 test (design note 019, extended on 8 Oct 2026): renewals, holds, cancellations, waivers and hand-offs to a librarian, from a single write to requests with two writes, a member found by a name two members share or by the number on their card, and refusals the rules require. The first eight are the original set and never change; the others bring their own members and books in their rows, so the shared fixture stays as it was.

Three refusals with no write pass for an agent that does nothing: `renew-held`, `hold-at-limit` and `renew-max-floor`. That is the floor, recorded in a workspace's baselines lock and reported by `habitat validate`. Every other task fails for an agent that does nothing, lists everything or hands off without naming a member, and every task added on 8 Oct 2026 also fails for one that writes whatever the tools allow on the customer's account. `fixtures/library-desk` is the reference workspace for fast local optimiser runs, with both locks committed.

## State

`content` is canonical JSON of every table, rows keyed by primary key, so a state diff names a row (`/loans/L0101/renewals`). `digest` is `sha256:` plus the SHA-256 of `content`. Building a database from content and dumping it again gives the same bytes, so reads never change the digest. `transfer_to_librarian` records the member in the librarian's queue; the free-text summary goes with the hand-over and is not stored, so wording cannot change the digest.

## Running the server standalone

```
uv run python -m habitat_pack_library.server --db library.db --task renew-first --port 8000
```

`--task` creates a new database file from a task's start state; without it, `--db` must name an existing file. The server speaks streamable HTTP at `/mcp`, on `127.0.0.1` by default. This is how a real system's database would be twinned.

## Tests

```
uv run pytest -q
```

`features/library.feature` covers B019.1, B019.4, B019.5, B019.7 and B019.8 to B019.14 (plus B012.3 and B012.4 for this pack). The standalone scenarios start the server on a free localhost port; nothing needs the network, a key or a model.
