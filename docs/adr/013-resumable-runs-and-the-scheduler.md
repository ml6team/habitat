# ADR-013. Runs resume from their own log; the scheduler is an event-sourced job queue

Status: accepted, 8 Oct 2026.

## Context

Phase 4's live runs took hours on local models and were started by hand: a live town day, a score matrix and an allocation experiment competed for one model slot, one had to be killed, and nothing would have survived a network error, a sleeping laptop or someone closing the app. The runs need a scheduler and orchestrator that is robust and allows replays, checkpoints, and pausing and resuming jobs and simulation runs. ADR-002 already makes every run an append-only, hash-chained event log and the town engine (ADR-012) is a pure step function.

## Decision

- **A run's log is its checkpoint.** Every input the engine cannot compute itself (an executor's outcome, a planner's reply, a visit, a visitor leaving, an outside case) is recorded as an `InputRecorded` event before the events it causes, and a day records everything needed to reopen it (its floor settings, tasks and capacity). Replaying the engine over the recorded inputs rebuilds the world at any step boundary; no snapshot is needed for correctness.
- **Resume is replay.** A town run restarted on an existing log replays it: every event the replay produces must equal the logged one, in order. Events the log is missing at its end (a step cut off mid-write) are appended; requests whose input was never recorded (an episode in flight) are issued again. A replay that disagrees with the log refuses to resume and names the first difference: the engine changed, or the log did.
- **Pause is a graceful stop.** A run stops at the next step boundary and exits with code 75 (`EX_TEMPFAIL`); a second signal stops at once, and the episode in flight is run again on resume. Resume is a restart.
- **Transient errors are not verdicts.** Connection errors, timeouts and 502 to 504 answers are retried with backoff; a case is never recorded as failed because the network was. A job that still cannot continue exits as interrupted, and the scheduler retries it later.
- **The scheduler is an event-sourced queue:** `runs/scheduler/events.jsonl`, hash-chained like a run's log, folded into the jobs' state. The CLI appends commands (submit, pause, resume, cancel) with a file lock per append; one `habitat orchestrate` process acts on them. Behind the `JobQueue` port of ADR-002: the local adapter is this file; Postgres (`SKIP LOCKED`) replaces it for several machines.
- **Jobs are typed values** (town days, score matrices, experiment arms, context rounds, environment searches, live floors), each run as a `habitat` subprocess with its own log. Choosing what runs next is a pure function: dependencies met, not paused, backoff elapsed, one job per run id, and the job's model claims within each backend's capacity (`models.yaml`, Ollama one slot by default).
- **The orchestrator survives itself.** On start it finds jobs a previous orchestrator left running whose process is gone, records them as interrupted and queues them; they resume from their run logs.

## Consequences

- A town day's log grows by one event per executor answer and per plan, and `DayStarted` carries the floor's settings and train tasks (a few kilobytes).
- An episode interrupted mid-flight is run again: its first attempt's archive remains, unreferenced by the log.
- Model-free jobs (allocation arms over a matrix without model planning) run side by side while a model job holds the only Ollama slot.
- Code changes between a crash and its resume can make a run unresumable; the replay says so instead of guessing.

## Alternatives rejected

- **Periodic snapshots of the engine's world:** a second source of truth that can disagree with the log, and a crash between log and snapshot still needs the log to repair it.
- **A workflow engine (Temporal, Prefect, Airflow):** another service to operate and another state store beside the event log, for a queue of tens of jobs.
- **Restarting interrupted runs from scratch:** hours of local episodes lost to a closed lid.

Details: design notes 036 and 037.
