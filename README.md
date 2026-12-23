# Habitat

**An open-source learning lab for autonomous workforces.** Habitat gives agents a simulated environment to work in, lets its learning harness change how they work, and measures whether the change made anything better.

> **Work in progress.** Habitat is research software. It changes often, breaks sometimes, and has not yet shown a repeatable gain.
>
> **Habitat is open source and community driven.** It is not an official ML6 tool, and ML6 does not support, maintain or warrant it. It comes "as is" under the [MIT licence](LICENSE), without warranty or liability of any kind.

![The experiment page: what each learning loop changed, and that 2 of 7 steps end right, the same as before the loops](docs/images/experiment.png)

## Why

**To figure out if we can build agentic environments that improve themselves.**

Agents can already rewrite their own prompts, tools and code. On its own that is change, not learning. To learn, an agent needs somewhere to practise, something that says what is better, and a way to keep a good change or undo a bad one. 

Building that lab is an exercise in **environment engineering**:

![Three strands wound into one rope. Sandbox: what can the agent safely see and do? Enterprise environment: what does it act on, and is that agent-ready? Learning environment: what counts as better, and what gets promoted?](docs/images/three-strands.png)

In Habitat:

- **Sandbox:** generated code runs in [gVisor](https://gvisor.dev) containers without network or keys. One gateway checks every model and tool call against the caller's key.
- **Enterprise environment:** a simulated organisation, with departments, agents, MCP tools, policies, databases and customers.
- **Learning environment:** a grader that replays the work, cases the learners never see, a gate for every change, and rollback.

Learning is done across all four layers of the agentic workforce:

| Layer | What it holds | In Habitat |
|---|---|---|
| **Model** | The weights, and which model does which job | Open-weight models (Qwen 3.5, Gemma 4) on [Ollama](https://ollama.com) or [vLLM](https://github.com/vllm-project/vllm). A loop can swap one for another; nothing is trained |
| **Context** | What the model sees: instructions, playbook, examples | [GEPA](https://github.com/gepa-ai/gepa) optimises the prompts, the playbook, the examples and the tool guides |
| **Harness** | The loop around the model: tools, checks, limits | A [DSPy](https://dspy.ai) program that triages a case, resolves it and can verify each write. GEPA's `optimize_anything` tunes its settings, and a coding agent writes plugins |
| **Environment** | The organisation, its cases, the grader and the rules of evidence | Tasks and databases from [τ-bench](https://github.com/sierra-research/tau2-bench). [EnvHarness](https://github.com/google-research/envharness) and [TreeQuest](https://github.com/SakanaAI/treequest) search for cases at the edge of what an agent can do. People own the grader and the rules |

GEPA searches over many candidates. A faster learner proposes one change at a time from an agent's failures; the recorded demo and the latest experiments use that one.

## Try it

You need [uv](https://docs.astral.sh/uv/), git, make and Node 22 or later. No model, no keys, no Docker.

```sh
git clone https://github.com/ml6team/habitat.git && cd habitat
make demo
```

Open http://127.0.0.1:8095. You see a **recorded experiment**: open-weight models on a workstation, four learning loops, three of which adopted changes. Read it from the top: 2 of 7 steps ended right before the loops, and 2 of 7 after them. The map replays the same record on the floor of the simulated office. The recording was made with an earlier version of the learning harness.

`make demo-live` plays the simulation itself, on a stub model that answers with scripted lines. It downloads τ-bench (about 1 GB), and its cases fail by design: it shows the mechanics and says nothing about any model.

## How it works

**The simulated organisation.** The example, `commerce-demo`, has four companies built from [τ-bench](https://github.com/sierra-research/tau2-bench)'s public datasets: a shop, an airline, a telco and a bank. Each has agents, tools, a policy and a database. A customer's own agent visits them in turn, for example to cancel a trip.

**Grading by replay.** The grader replays every tool call an agent made and compares the final database with the correct one. No model judges success.

**The learning harness.** Four agents improve the ones at work. Each is a recursive language model (DSPy's [`RLM`](https://dspy.ai/api/modules/RLM/#examples)): it writes code to query the record of past work, instead of reading it all.

| Agent | Implementation |
|---|---|
| **Diagnostic agent** | Compares failed cases with passing ones, in code and read-only SQL. Returns each class of failure as a query that selects its cases, with the cause, the layer to change and what would prove it wrong. |
| **Performance agent** | First plans a fix for one diagnosis, or rejects the diagnosis if the data does not support it. Then writes the change to the agent's instructions, playbook or harness settings, itself or with help from a learner. |
| **Lab agent** | Proposes one move at a time, such as diagnose, plan, trial, measure, adopt, refuse or stop, guided by a strategy it can rewrite between experiment runs. Code checks that each move is allowed, then makes it. |
| **Tracker agent** | Runs at the end of each loop. Writes what was tried and how it ended to a versioned memory, which the other agents read in later loops. |

**How a change is judged:**

1. A **trial** plays the changed agent on failed cases it may learn from.
2. A **held-out reading** plays cases no learner has read, with and without the change, in pairs.
3. A **check of the processes** looks for harm elsewhere in the organisation.
4. A gain is **verified** only when it passes the test and the check. Code decides that; no agent can.

Every model and tool call goes through one gateway, untrusted code runs in a gVisor sandbox, and everything that happens is an event in an append-only log. [`docs/adr`](docs/adr/README.md) shows how the parts fit, and why they are the way they are.

## Run your own

| For | You also need |
|---|---|
| The full stack (`make up`) | Docker with Compose, and gVisor (`SANDBOX_RUNTIME=runc` runs without it, with weaker isolation) |
| Local models | [Ollama](https://ollama.com) (`make ollama-models`), or a workstation with vLLM (`make workstation-up`) |
| Hosted models | A Google Cloud project with Vertex AI. This costs money: set a budget first |

| Task | Command |
|---|---|
| List every command | `make help` |
| Start, check and stop the stack | `make up PROFILE=local_fast`, `make doctor`, `make down` |
| Play and grade one case | `make episode DEPARTMENT=airline TASK=3` |
| Plan, run and report an experiment, which runs learning rounds | `make lab-plan`, `make lab`, `make lab-report`, each with `EXPERIMENT=...`; the command is `habitat experiment` |
| Check your changes | `make check web-check` |

To bring your own department, start from [`fixtures/library-desk`](fixtures/library-desk): a small example with its own tools, policy, tasks and grader.

## Not built yet

- Learning from a real deployment's traces, end to end. Adapters for exported traces exist; the experiments have only used the simulation.
- Changes to the model or the organisation that start from a diagnosis.
- A held-out reading with enough cases to detect a moderate gain reliably.

## Join in

Clone it, fork it, change it. [Open an issue](https://github.com/ml6team/habitat/issues) with an idea, a bug or an experiment that proves us wrong. Only maintainers commit here, so pull requests from outside are switched off; [`CONTRIBUTING.md`](CONTRIBUTING.md) explains how a change gets in. Report security problems privately, as [`SECURITY.md`](SECURITY.md) says. There is no support desk.

## Licence

[MIT](LICENSE). Third-party notices are in [`THIRD_PARTY_NOTICES`](THIRD_PARTY_NOTICES). τ-bench is by Sierra Research and is named here without implying endorsement. Habitat is not related to Meta's Habitat simulator or to Chef Habitat.
