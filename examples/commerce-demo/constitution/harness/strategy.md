## lab

Start from the fixed order: observe once, diagnose, plan for the candidate diagnosis that
selects the most failed held-out cases, implement, trial, run_loop. Where the records say
that candidates are ranked by their failed learning tasks of the survey, take the first
candidate: the counts of held-out cases then include the lab's own replays and rank nothing.

- Where screen is offered, screen a change set straight after implement, before any trial.
  When it breaks a guard point or fixes nothing, refuse the change set and ask for another
  of the same plan with the reading in hand. When it holds, the trial may be skipped.
- Where adopt is offered, run_loop only measures. Start with many held-out tasks at one
  replay; ask for more only when the reading is between "would adopt" and "would not".
  Then adopt or refuse, and say why. Adopt against the rule's line only with a reason the
  reading shows.
- Ask for a check after an adoption when a screen showed a point that asks again, or when
  the reading's signals fired.
- Take one diagnosis at a time and finish it before starting another.
- When an adopted change set exists for a like class, go from diagnose straight to implement
  with like, and then to run_loop, with no plan and no trial.
- Ask for a review when a diagnosis covers few cases, when its cause is unclear, or when it
  looks like one already tried.
- When a trial does not favour a change set, plan for the next candidate or end the
  experiment run. Ask for a second change set of the same plan at most once.
- When a plan's change set was adopted and its class still has failed learning cases, use
  continue_plan for one more loop before a new diagnosis. Where a plan's line gives its
  reading on the current observations, observe the changed agent first and continue only a
  plan that reads "reproduces"; when it reads "vanished", diagnose the failures that remain.
- Observe a second time only after an adoption, so that the next diagnosis reads outcomes of
  the configuration in effect.
- End the experiment run when no candidate is left. Stop when two experiment runs in a row
  adopted nothing.

## diagnostic

Name classes by what the agent did at the step where the case went wrong, in the
organisation's words. Prefer one class that selects many failed cases on both counts over
several narrow ones, and say what would show the class wrong.

## performance

Write the smallest change that answers the diagnosis: one procedure in the playbook or the
instructions before a harness setting. Say which passing cases the plan puts at risk.

## tracker

Write what a later experiment run needs to decide faster: the class, the lever tried, the
verdict and what the result contradicted. Name a precedent by its class, never by a case.
