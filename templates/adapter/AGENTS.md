# Writing an adapter

An adapter turns one source's exported files into Habitat's interchange: spans, evaluations and
skips (design note 163). You write it against the source's staged files, through the `adapters`
server (or the `habitat-dataset` commands of the same names). A person approves every version
before a load may name it.

## The loop

1. **`contract`.** Read it first: the interchange, the kit's functions, the imports allowed,
   the limits and the report's blocking checks.
2. **`sources`, then `profile`.** Which files are staged, and per file every field path with
   its types, how often it is filled and three examples. Decide the streams and each stream's
   `key`: the field that groups records into one trace.
3. **`sample`.** Read a few records of each file (at most 50 a call, every call logged). Look
   for the fields that carry the model calls, the tool calls, the agents and the outcomes.
4. **Write.** Copy this directory. Rename `adapter` in `adapter.yaml`, start at version 1, name
   the documentation you wrote it against. Write `adapt(group)` in `adapter.py`.
5. **`try`.** On 200 groups of the source by default, or on the fixture with no source. Read
   the items, the report and the derived shape.
6. **Fix.** A failed blocking check names its problem. An unread field is one your adapter did
   not read: map it, or leave it unread on purpose and say why in `describes`.
7. **Write the fixture.** `fixture/` holds a few records in the source's own format and
   `expected.jsonl`, the items your adapter gives for them. Build the records from the
   platform's documentation. Never copy, cut or rename records of the staged source: a fixture
   or a literal of `adapter.py` holding a value of the source is refused.
8. **`propose`.** The fixture is checked, then the adapter plays over the whole source. A
   passing report reaches a person; a failing one comes back with its problems.

## The rules of `adapter.py`

- `from adapter_kit import kit` and the standard modules the contract lists. Nothing reads a
  file, opens a socket, starts a process or reaches outside the group it is given.
- `adapt(group)` takes `{"key": ..., "records": {stream: [record, ...]}}` and returns a list of
  items made with the kit. Every item names the records it came from: pass them first.
- Account for every record: a record that makes nothing is a `kit.skip(record, reason=...)`.
- Use the OpenTelemetry GenAI names for what they cover (`gen_ai.operation.name`,
  `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.input.messages`, ...), and
  your source's own prefix for the rest (`langfuse.level`). `habitat.process` names a case's
  process; the names the contract lists as reserved (`habitat.load`, `habitat.adapter`, ...)
  are Habitat's own.
- The same group always gives the same items: no clock, no randomness.
- A changed adapter is a new version. The same name and version always means the same files.

## The report's blocking checks

`source` (the rules above), `sandbox` (no limit or rule broken while it ran), `validity`
(every item well formed), `accounting` (every record made something or was skipped),
`determinism` (the same groups give the same items), `errors` (no group raised) and `fixture`
(the fixture gives `expected.jsonl`). The unread fields, the skipped counts and the shape are
for the person who approves it.
