# Constitution

Human-owned. The system may read these files and propose changes; only a person changes them.

Before anything is optimised, draw the two locks and review them:

```
habitat splits draw --workspace .      # writes splits.lock.json from splits.yaml
habitat baselines lock --workspace .   # writes baselines.lock.json from baselines.yaml
habitat validate .                     # every stage must pass
```

The gate (`gate.yaml`), the training reward (`reward.yaml`), the known hacks (`hacks.yaml`)
and the envelope (`envelope.yaml`: what each layer may change) are yours too: a learned change
goes live only through the gate, and in supervised mode only when a person approves it (design
notes 021, 022 and 040).

The rubric judges (`judges/completion.yaml` and `judges/quality.yaml`, design note 079) are
yours too: they score task completion and work quality on every train and validation episode,
advisory only, and are calibrated against people's reviews before the gate may hold on them.

Who is asked, and who may answer (`people.yaml`, design note 061): every handoff, waiting gate
decision, plugin approval and tamper alarm raises a request to a person; a share of each agent's
episodes is sampled for review; a simulated person may answer only the routes this file allows.
It also records who drafted the graders and the sealed tasks: people, always (note 059).
