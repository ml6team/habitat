# ADR-015. The model layer: triage as a verified classification, an owned LoRA specialist served natively, a strict gate

Status: accepted, 8 Oct 2026; design notes 044 to 047.

## Context

Plan §5's model layer moves one routine decision from a rented model to an owned one, step 4 of the maturity ladder ("gated weight updates on open models"). It carries the cost and sovereignty argument of the post. Three things made it hard: the decision (triage) was free text that only a judge could grade; training needs Metal or CUDA, which the compose stack lacks; and weight changes must stay under a person (the envelope's `gate: strict`).

## Decision

1. **Triage is a classification over the department's processes.** Packs declare processes (label, description) through an optional SDK capability and label a task from its gold calls with a pure `process_of`. The grader alone applies it and answers only correct or not, on train and validation tasks; sealed triage accuracy leaves the grader in aggregates (note 044).
2. **The training data are the rented model's verified decisions** on cached openings: rejection sampling checked by the grader, not by episode outcome. Openings are cached per (department, task, seed) in the run, so both arms of every comparison read the same customer words, and the customer model is called once (note 045).
3. **The specialist is a LoRA on Qwen3-0.6B,** trained by `apps/trainer` (torch, transformers, PEFT, TRL), native only (MPS or CUDA), on the same pure prompt the rollout sends. The adapter is a content-addressed blob in the artefact store; a `ModelRoute` artefact (kind `model`) points an agent's triage at a rented role or an owned adapter (note 046).
4. **Serving is the trainer's own OpenAI-compatible server** on the host, adapters loaded by model name (`qwen3-0.6b@<blob id>`). Owned calls go direct, not through agentgateway, until the gateway's configuration can follow promotions; episodes that use an owned route are recorded ungoverned (note 046).
5. **The model gate is strict:** paired validation triage gain, sealed triage non-inferiority from the grader, optional episode evidence; the outcome is reject or hold, never promote. A person promotes (note 047).

## Consequences

- The owned model is gated on the decision it makes, measured directly; an episode-level effect is optional evidence.
- The trainer's environment holds torch: it is not in compose and not in the default `make check`; it has its own `make` targets.
- Owned traffic is outside the gateway's budgets and traces for now; the episode records say so.
- Packs without processes simply have no model layer; nothing else changes for them.
- Telecom's labels follow the fix the gold applies, so a few MMS complaints are labelled as mobile-data fixes; the rule is documented and tested, not hidden.

## Alternatives rejected

- **Free-text triage graded by a judge:** a judge never decides promotions.
- **Decisions from full episodes that passed:** costly, unpaired, and an episode's verdict does not verify its triage.
- **Ollama or vLLM for the adapter:** Ollama does not serve PEFT adapters by name; vLLM is the Workstation profile's later option.
- **Promoting owned models autonomously within the envelope:** the envelope keeps weight changes with a person.
