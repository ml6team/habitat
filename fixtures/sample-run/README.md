# Sample run

Two simulated working days on the reference office floor (`examples/commerce-demo`) and the night between them, in which every layer learns. It is what the control image replays when it starts (`docker run -p 8080:8080 habitat`).

- **Day one:** the town engine (design note 031) runs twelve agents in four department rooms, cases arriving from each department's train tasks, demand shocks that move from retail to airline, banking and telecom, the dispatcher sending badge holders to help, and handed-off cases landing on the review desk.
- **The night** (design note 057): seeds on every agent's context and harness and on Ava's model route; a context round for Ava with paired validation episodes and sealed evidence, promoted by a person; a planted candidate for Cleo that the gate rejects; a harness round for Ava a person approves; a model round for Ava (verified triage decisions, a trained adapter, a strict gate held and approved by a person); a harness candidate for Ben still waiting for a person; an environment search for retail, adopted by a person; a promotion for Dev that a person rolls back.
- **Day two:** the floor again, with the bundles the night produced.

**The model round is history.** Design note 121 removed owned model training and the model layer. The sample run keeps the night it recorded, as any older log does: the model-layer events still load, stay on the Timeline and set no active artefact.

**Everything is synthetic.** Verdicts, token counts and decisions are seeded draws or fixed fictions, recorded through the same values the real code paths write; nothing in this log was run or graded by a model. Every view labels it `SAMPLE RUN · VERDICTS SYNTHETIC`.

- `events.jsonl`: the hash-chained event log (design note 001).
- `expected-state.json`: the Python fold of that log. The frontend's TypeScript fold must equal it (design notes 008 and 035, B008.5 and B035.4).
- `trajectories/`: the archives of the night's graded episodes, so the desk, the trace and the trajectory diff open.
- `artefacts/`: the contents of every registered context, harness profile, model route and environment variant, so the per-layer views show them.
- `generate.py`: regenerates all of it, deterministically: `make sample`. `habitat town replay-check` verifies both days against the engine.
