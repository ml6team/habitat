Feature: The gate runs cheap evidence first and a person promotes
  `habitat gate` checks the envelope and the sealed-evaluation limit before any episode,
  runs validation before the sealed set, records the decision, and in supervised mode
  promotes only on a person's approval. Design note 021.

  Scenario: B021.6 A candidate outside the envelope is rejected before any episode runs
    Given a run in which "ava" has the seed context active
    And a context for "ben" registered as a candidate for "ava"
    When the gate is asked about it
    Then the decision is "reject" naming the envelope
    And no service was called

  Scenario: B021.7 A spent sealed-evaluation limit refuses before any episode runs
    Given a run in which "ava" has the seed context active
    And a candidate context proposed for "ava"
    And "ava" has used all its sealed evaluations
    When the gate is asked about it
    Then the gate refuses naming the limit
    And no service was called

  Scenario: B021.3 A candidate with no validation gain is rejected without touching the sealed set
    Given a run in which "ava" has the seed context active
    And a candidate context proposed for "ava"
    And the candidate and the live context pass the same validation tasks
    When the gate is asked about it
    Then the decision is "reject" naming the validation gain
    And the grader was never asked for sealed evidence

  Scenario: B021.11 A person approves a recommended promotion
    Given a run in which "ava" has the seed context active
    And a candidate context proposed for "ava"
    And the candidate passes one more validation task than the live context
    And the grader's sealed evidence is within the margin
    When the gate is asked about it and the operator approves
    Then the decision is "promote"
    And the candidate is the active context of "ava"
    And the promotion is recorded by a person

  Scenario: B021.11 A person declines a recommended promotion
    Given a run in which "ava" has the seed context active
    And a candidate context proposed for "ava"
    And the candidate passes one more validation task than the live context
    And the grader's sealed evidence is within the margin
    When the gate is asked about it and the operator declines
    Then the decision is "promote"
    And the seed is still the active context of "ava"
    And the log records the decline by a person

  # The balanced gate (note 059) and people in the loop (note 061), on gate.yaml version 1.

  Scenario: B059.2 A candidate whose gating episode passes the per-episode ceiling is rejected
    Given a run in which "ava" has the seed context active
    And a candidate context proposed for "ava"
    And the candidate passes one more validation task than the live context
    And the grader's sealed evidence is within the margin
    And the per-episode ceiling in budgets.yaml is 50 tokens
    When the gate is asked about it
    Then the decision is "reject" naming the ceiling

  Scenario: B059.5 Validation evidence counts the handoffs the grader finds unwarranted
    Given a run in which "ava" has the seed context active
    And a candidate context proposed for "ava"
    And the candidate hands off on every validation task, where the grader says no task's gold has a handoff
    When the gate is asked about it
    Then the decision's validation evidence gives the candidate an unwarranted handoff rate of 1.0 and the live context 0.0

  Scenario: B061.8 A supervised recommendation raises a request, and the person's approval names it
    Given a run in which "ava" has the seed context active
    And a candidate context proposed for "ava"
    And the candidate passes one more validation task than the live context
    And the grader's sealed evidence is within the margin
    When the gate is asked about it and the operator approves
    Then the log holds a request on the gate, in the loop, for the decision
    And the promotion names that request and the log checks clean

  Scenario: B061.8 A deferred recommendation leaves its request open for a person
    Given a run in which "ava" has the seed context active
    And a candidate context proposed for "ava"
    And the candidate passes one more validation task than the live context
    And the grader's sealed evidence is within the margin
    When the gate is asked about it and the operator defers
    Then the log holds a request on the gate, in the loop, for the decision
    And the request is open

  Scenario: B059.8 An autonomous gate holds an agent whose work people have not checked
    Given a run in which "ava" has the seed context active
    And the gate runs in autonomous mode
    And a candidate context proposed for "ava"
    And the candidate passes one more validation task than the live context
    And the grader's sealed evidence is within the margin
    When the gate is asked about it
    Then the decision is "hold" naming the autonomy precondition
    And the log holds a request on the gate, in the loop, for the decision

  Scenario: B061.8 An autonomous promotion is sent for review on the loop
    Given a run in which "ava" has the seed context active
    And the gate runs in autonomous mode
    And a person reviewed every one of "ava"'s episodes, agreeing with the grader
    And a candidate context proposed for "ava"
    And the candidate passes one more validation task than the live context
    And the grader's sealed evidence is within the margin
    When the gate is asked about it
    Then the decision is "promote"
    And the candidate is the active context of "ava"
    And the log holds a request on the gate, on the loop, for the promotion

  Scenario: B059 habitat rescore re-decides a recorded decision from its aggregates
    Given a run's log holding last night's harness decision for the library desk
    When habitat rescore runs on that decision under note 059's version 1 policy
    Then it exits 0
    And it prints "reject" with the validation tie as the only reject reason

  Scenario: B081.11 habitat rescore reads the judge's calibration from before the decision
    Given a run's log holding a decision whose sealed completion fell from 0.9 to 0.5
    And 50 episodes reviewed by real people in agreement with the completion judge before the decision
    And the same episodes reviewed again by real people against the completion judge after it
    When habitat rescore runs on that decision under the reference workspace's policy
    Then it exits 0
    And its completion reason is "hold" and says "the judge is calibrated (50 labels, 100% agreement with people)"
