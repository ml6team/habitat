# habitat-control

The control plane and the `habitat` CLI (design notes 003 to 005, 016, 017).

| Command | Does |
|---|---|
| `habitat init DIR` | Writes a starting workspace on the example library pack |
| `habitat validate [DIR]` | Manifests, then the grader tests |
| `habitat splits draw`, `habitat baselines lock` | Draw the split lock and lock the floor (constitution changes: review and commit) |
| `habitat up`, `habitat down` | Start and stop the env runtime, rollout worker and grader locally |
| `habitat episode --department D --task T` | Run, grade and record one episode |
| `habitat play --department D --task T --as customer\|agent` | A person in one seat; graded and recorded |
| `habitat replay [LOG]` | Serve a recorded run read-only, with its episodes and trajectories |
| `habitat doctor`, `habitat gateway render` | What this machine can run; the agentgateway configuration |

Runs are written to `HABITAT_DATA_DIR` (default `./runs`): `runs/<run>/events.jsonl` and `runs/<run>/trajectories/`.
