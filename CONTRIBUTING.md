# Contributing

Habitat is a community project and work in progress. Ideas, bug reports, new experiments and disagreement with our choices are all welcome.

## How to take part

- **Open an issue.** Say what should happen and how we would know it worked. For a bug, give the command and its last lines of output.
- **Fork it.** The licence lets you change it and build on it. If your fork does something useful, link it in an issue.
- **Pull requests from outside are switched off.** Only maintainers commit here. When an idea or a fix from an issue goes in, the commit names the issue.

Maintainers answer when they can. There is no promised response time. Code or text you post in an issue may be used here under the [MIT licence](LICENSE).

## Making a change (maintainers, and forks that want to stay close)

1. **Say the behaviour first:** what it should do, and what it must refuse.
2. **Write it as a Gherkin scenario,** then a failing test (pytest-bdd), then the code. Never weaken a test to make it pass.
3. **Run the checks:** `make check` (format, lint, types, import contracts and offline tests of every Python project) and `make web-check`. Add `make e2e` when you touch the pages, and `make container-test` when you touch an image. `make setup` installs what they need.
4. **Merge through a reviewed pull request.**

## What the numbers mean

Code, tests and decision records mention `note 159` or `B159.42`. A note is a design note from Habitat's working documents, which are not published. `B159.42` is behaviour 42 of note 159; the scenario or test with that number says what it is. New work does not need a number. If you need the reasoning behind one, ask in an issue.

## Code style

- **A functional core and an imperative shell:** immutable values and pure functions, effects at the edges, seeds and clocks passed in.
- **Python 3.12:** pyright strict on `src`, ruff, no inheritance for behaviour. Import contracts keep every `core` free of input and output, and every app free of provider SDKs and of other apps' packages.
- **TypeScript:** strict, Biome, function components, state as reducers over the event stream.
- **The event log is append-only.** Add event types or optional fields; never change existing ones. Mirror every fold rule in `web/src/domain/reduce.ts` and run `make api-types`.
- **Lasting choices** get a short record in [`docs/adr/`](docs/adr/README.md), in the folder of their domain. When a decision changes, rewrite its record and its date. Nothing else about how a change was decided is committed: design notes, behaviour lists, run results and progress logs stay in the maintainers' working documents.

## Keep it public

No keys, tokens, local paths, or names of clients or private tools in code, commits, sample runs or screenshots. All data is synthetic or comes from τ-bench. The commit hooks (`make hooks`) scan for secrets and local paths.

## Dependencies

Pinned exactly, with hashes, and at least seven days old (`exclude-newer`). Add an exception for one package rather than moving the cutoff. Permissive licences only; record a new one in `THIRD_PARTY_NOTICES`.

Report security problems privately, as [`SECURITY.md`](SECURITY.md) says. Be kind: [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).
