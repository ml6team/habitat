Feature: A round's results carry the scorecard's measures, and validation selects on the gate's
  Every job a learner runs returns the judges' scores and feedback, the episode's cost and
  people's notes on earlier train episodes; every evaluation the round records carries the
  measures over the same episodes; control puts a candidate forward only when the gate's
  own cost and handoff limits hold on validation. Design note 082.

  Scenario: B082.1 A validation job carries no people's notes
    Given a run in which "ava" has the seed context active
    And people reviewed earlier episodes of "ava" on train task "1" and validation task "7"
    And a job API for agent "ava"
    When the learner runs validation task "7" and train task "1"
    Then the validation result carries no review
    And the train result carries the review of task "1" with its note, marked real

  Scenario: B082.2 Under gate.yaml version 0 a best candidate that costs too much per episode is not put forward
    Given a run in which "ava" has the seed context active
    And the workspace's gate.yaml is version 0
    And a learner whose candidate passes validation task "7" at three times the seed's tokens
    When a context round runs for "ava"
    Then no candidate is put forward for the gate
    And the round names "tokens per episode" and the gate's limit

  Scenario: B082.2 Under gate.yaml version 0 a best candidate whose handoffs rose past the guard is not put forward
    Given a run in which "ava" has the seed context active
    And the workspace's gate.yaml is version 0
    And a learner whose candidate passes validation task "7" by handing off where the seed does not
    When a context round runs for "ava"
    Then no candidate is put forward for the gate
    And the round names "handoffs"

  Scenario: B082.2 A best candidate within the gate's limits is put forward
    Given a run in which "ava" has the seed context active
    And a learner that evaluates the seed and one candidate on validation task "7" and proposes the candidate
    And the candidate passes validation task "7" at the seed's tokens
    When a context round runs for "ava"
    Then the candidate is put forward for the gate

  Scenario: B082.3 Unknown measures are unset and their checks skipped with the reason
    Given a run in which "ava" has the seed context active
    And a learner whose candidate passes validation task "7" by handing off where the seed does not
    And the gate's policy checks unwarranted handoffs
    When a context round runs for "ava"
    Then the candidate's validation evaluation has no unwarranted handoffs
    And the round says the unwarranted handoffs check was skipped because the warrant is unknown

  Scenario: B082.9 A context round's evaluations carry the measures
    Given a run in which "ava" has the seed context active
    And scripted judges that score completion 1.0 and quality 0.5 on retail
    And a learner that evaluates the seed and one candidate on validation task "7" and proposes the candidate
    When a context round runs for "ava" with the judges
    Then each validation evaluation carries input, cached and output tokens, seconds, closure, handoffs, completion 1.0 and quality 0.5

  Scenario: B082.9 A harness round's evaluations carry the measures
    Given a run in which "ava" has the seed context active
    And scripted judges that score completion 1.0 and quality 0.5 on retail
    And a harness learner that evaluates the seed profile and one candidate on validation task "7" and proposes the candidate
    When a harness round runs for "ava" with the judges
    Then each validation evaluation carries input, cached and output tokens, seconds, closure, handoffs, completion 1.0 and quality 0.5

  Scenario: B082.9 Measures are computed over the same episodes as proxy and verified
    Then for any jobs, each evaluation's rates lie in [0, 1] and its means between the jobs' extremes

  Scenario: B082.10 A task and its variant are two task scores
    Given jobs of one context on train task "1" on the base and on variant "sha256:v1"
    When the round's evaluations are built
    Then the train evaluation has two task scores for task "1", one with the variant

  Scenario: B082.12 A round reports the judges' agreement with people
    Given a run in which "ava" has the seed context active
    And scripted judges that score completion 1.0 and quality 0.5 on retail
    And a learner that evaluates the seed and one candidate on validation task "7" and proposes the candidate
    When a context round runs for "ava" with the judges
    Then the round reports the completion and the quality judge's agreement with real and with simulated people

  # Note 082, amended 10 Oct 2026: rounds select under the gate.yaml version the file names.

  Scenario: B082.13 Under gate.yaml version 1 a best candidate that costs too much per resolved task is not put forward
    Given a run in which "ava" has the seed context active
    And a learner whose candidate and the seed both pass validation task "7", the candidate at three times the seed's tokens
    When a context round runs for "ava"
    Then no candidate is put forward for the gate
    And the round names "tokens per resolved task" and the limit "+25%"

  Scenario: B082.13 Under gate.yaml version 1 a best candidate whose unwarranted handoffs rose past the guard is not put forward
    Given a run in which "ava" has the seed context active
    And a learner whose candidate passes validation task "7" by handing off where the seed passes without
    And the grader says no task's gold calls for a handoff
    When a context round runs for "ava"
    Then no candidate is put forward for the gate
    And the round names "unwarranted handoffs" and the limit "5%"

  Scenario: B082.14 Under gate.yaml version 1 tokens per episode no longer stop a candidate that is cheaper per resolved task
    Given a run in which "ava" has the seed context active
    And a learner that evaluates the seed and one candidate on validation tasks "7" and "8"
    And the seed passes only task "7" at 100 tokens an episode and the candidate passes both at 160
    When a context round runs for "ava"
    Then the candidate is put forward for the gate
    And the round's selection says "tokens per resolved task 160.0 against 200.0 (-20%)"
    And the round's selection does not mention "tokens per episode"

  Scenario: B082.15 Under gate.yaml version 0 the round checks tokens per episode and all handoffs
    When the round's limits are read from gate.yaml version 0
    Then they compare tokens per episode at +50% and all handoffs at 15 points

  Scenario Outline: B082.15 Under gate.yaml version 1 the round checks what the gate checks
    When the round's limits are read from gate.yaml version 1 with cost basis "<basis>"
    Then they compare <tokens>, <seconds> and <handoffs>

    Examples:
      | basis             | tokens                               | seconds                               | handoffs                         |
      | per_resolved_task | tokens per resolved task at +25%     | seconds per resolved task at +25%     | unwarranted handoffs at 5 points |
      | per_episode       | tokens per episode at +50%           | no seconds                            | unwarranted handoffs at 5 points |

  Scenario: B082.16 A round and its gate agree on the same validation evidence
    Then for any fully measured validation episodes and any gate policy, the round refuses on a measure exactly when the gate refuses on it
