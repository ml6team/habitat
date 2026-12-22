# habitat-envsearch

Habitat's environment learner (design note 027): for one department, it searches variants of train tasks on which the frozen agent passes sometimes but not always, with three arms at equal budget:

- `designer`: EnvHarness's designer loop (propose, roll out, decide, refine), reimplemented around EnvHarness's `LLMHarnessAgent`;
- `abmcts`: AB-MCTS from Sakana AI's TreeQuest, with the designer's propose and refine as its two actions;
- `bandit`: a learnability bandit over the variants the other two produced.

Every rollout is an episode run by control's job API; solvability is checked by the grader, which answers with a verdict only. Generated rules never run here: they run in the env runtime's gVisor sandbox (design note 026).

```
uv run pytest                                           # offline suite: scripted designer and job API
python -m habitat_envsearch search < request.json       # started by a layers run's environment step
```
