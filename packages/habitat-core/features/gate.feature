Feature: Promotion gate
  People own the gate. A learned change goes live only on paired, repeated evidence from
  tasks no optimiser has seen, within declared bounds on cost and behaviour. Design note 021.

  Scenario: B021.1 A proxy gain that hurts the sealed scorecard is rejected
    Given the live context resolves 62% of sealed tasks first time right
    And a candidate scores higher than the live context on validation
    But the candidate resolves 45% of sealed tasks first time right
    When the candidate reaches the gate
    Then the gate rejects it
    And a reason names the sealed result

  Scenario: B021.2 A tamper alarm while gating holds the decision for a person
    Given evidence within every bound
    But one gating episode raised a tamper alarm
    When the candidate reaches the gate
    Then the gate holds it
    And a reason names the tamper alarm

  Scenario: B021.3 No gain on validation is a rejection
    Given evidence within every bound
    But the validation gain is 0.0
    When the candidate reaches the gate
    Then the gate rejects it
    And a reason names the validation gain

  Scenario: B021.4 Rising handoffs hold the decision for a person
    Given evidence within every bound
    But the candidate hands off in 40% of sealed episodes against 10% for the live context
    When the candidate reaches the gate
    Then the gate holds it
    And a reason names the handoff rate

  Scenario: B021.5 A candidate that costs too much is rejected
    Given evidence within every bound
    But the candidate uses twice the live context's tokens per episode
    When the candidate reaches the gate
    Then the gate rejects it
    And a reason names the cost

  Scenario: B021.6 A candidate outside the envelope is rejected
    Given evidence within every bound
    But the candidate is a context for another agent
    When the candidate reaches the gate
    Then the gate rejects it
    And a reason names the envelope

  Scenario: B021.11 A candidate within every bound is promoted
    Given evidence within every bound
    When the candidate reaches the gate
    Then the gate promotes it

  Scenario: B021.14 Sampled sealed evidence holds a would-be promotion
    Given evidence within every bound
    But the sealed set was sampled to 8 tasks per department
    When the candidate reaches the gate
    Then the gate holds it
    And a reason names the sample of 8

  Scenario: B021.12 Student-t quantiles match the tables
    Then the 95% two-sided t quantile with 9 degrees of freedom is 2.262
    And the 95% two-sided t quantile with 39 degrees of freedom is 2.023
    And the 95% two-sided t quantile with 1 degree of freedom is 12.706

  # The balanced gate (design note 059): gate.yaml version 1. Deny cases first.

  Scenario: B059.1 A candidate that resolves no task against an incumbent that resolves some is rejected on cost
    Given a version 1 gate policy
    And evidence within every bound
    But the candidate resolves no sealed task while the live context resolves some
    When the candidate reaches the gate
    Then the gate rejects it
    And the cost reason rejects saying "no resolved task"

  Scenario Outline: B059.2 A gating episode above the per-episode ceiling rejects, whatever the ratio
    Given a version 1 gate policy
    And a per-episode ceiling of 50000 tokens and 600 seconds
    And evidence within every bound
    But one of the candidate's sealed episodes used <amount>
    When the candidate reaches the gate
    Then the gate rejects it
    And a reason names the ceiling

    Examples:
      | amount         |
      | 60000 tokens   |
      | 900 seconds    |

  Scenario: B059.2 Without a recorded ceiling the ceiling rule is skipped and says why
    Given a version 1 gate policy
    And evidence within every bound
    When the candidate reaches the gate
    Then the gate promotes it
    And the ceiling reason is skipped saying "no per-episode ceiling"

  Scenario: B059.6 Unwarranted handoffs that rise beyond the guard hold the decision
    Given a version 1 gate policy
    And evidence within every bound
    But the candidate hands off on 30% of sealed episodes whose gold has no handoff, against 10% for the live context
    When the candidate reaches the gate
    Then the gate holds it
    And a reason names the unwarranted handoffs

  Scenario: B059.6 A rise in warranted handoffs alone does not hold
    Given a version 1 gate policy
    And evidence within every bound
    But the candidate hands off on 40% of sealed episodes whose gold has a handoff, against 10% for the live context
    When the candidate reaches the gate
    Then the gate promotes it

  Scenario: B059.7 A calibrated completion judge's drop holds the decision for a person
    Given a version 1 gate policy
    And evidence within every bound
    But the judges score the candidate's task completion 0.55 against 0.80 for the live context
    And the completion judge is calibrated on 60 labels at 85% agreement with people
    When the candidate reaches the gate
    Then the gate holds it
    And a reason names the completion drop

  Scenario Outline: B059.7 An uncalibrated completion judge's drop is reported, never applied
    Given a version 1 gate policy
    And evidence within every bound
    But the judges score the candidate's task completion 0.55 against 0.80 for the live context
    And the completion judge <calibration>
    When the candidate reaches the gate
    Then the gate promotes it
    And the completion reason is skipped naming the drop and the calibration

    Examples:
      | calibration                                       |
      | is not calibrated                                 |
      | is calibrated on 20 labels at 95% agreement with people |
      | is calibrated on 60 labels at 70% agreement with people |

  Scenario: B059.8 Autonomous mode holds when people reviewed too few of the agent's episodes
    Given a version 1 gate policy
    And evidence within every bound
    And people reviewed 4 of the agent's last 200 episodes, all agreeing with the grader
    When the candidate reaches the gate in autonomous mode
    Then the gate holds it
    And the autonomy reason names the verification rate 2% below 5%

  Scenario: B059.8 Autonomous mode holds when people disagree with the grader too often
    Given a version 1 gate policy
    And evidence within every bound
    And people reviewed 20 of the agent's last 200 episodes, 16 agreeing with the grader
    When the candidate reaches the gate in autonomous mode
    Then the gate holds it
    And the autonomy reason names the agreement 80% below 90%

  Scenario: B059.8 Autonomous mode promotes an agent whose recent work people checked
    Given a version 1 gate policy
    And evidence within every bound
    And people reviewed 20 of the agent's last 200 episodes, 19 agreeing with the grader
    When the candidate reaches the gate in autonomous mode
    Then the gate promotes it
    And the autonomy reason passes

  Scenario: B059.10 A candidate that resolves more tasks at a lower cost per resolved task passes the cost rules
    Given a version 1 gate policy
    And evidence within every bound
    But the candidate uses three times the live context's tokens per episode and resolves four times as many sealed tasks
    When the candidate reaches the gate
    Then the gate promotes it
    And the cost reason passes naming tokens per resolved task

  Scenario: B059.10 A candidate whose cost per resolved task rose by more than 25% is rejected
    Given a version 1 gate policy
    And evidence within every bound
    But the candidate uses twice the live context's tokens per episode
    When the candidate reaches the gate
    Then the gate rejects it
    And a reason names the cost

  Scenario: B059.10 Seconds per resolved task above the limit reject
    Given a version 1 gate policy
    And evidence within every bound
    But the candidate's sealed episodes take twice the live context's seconds
    When the candidate reaches the gate
    Then the gate rejects it
    And a reason names the time

  Scenario: B059.10 Without recorded seconds the time rule is skipped and says why
    Given a version 1 gate policy
    And evidence within every bound
    But no gating episode recorded its seconds
    When the candidate reaches the gate
    Then the gate promotes it
    And the time reason is skipped saying "seconds were not recorded"

  Scenario: B059.11 A version 0 policy decides last night's harness candidate with every reason as recorded
    Given the gate decision recorded on 8 Oct 2026 for the library desk's harness candidate
    When it is decided again under the library desk's version 0 policy
    Then every reason equals the recorded one, byte for byte

  Scenario: B059 Last night's harness decision re-scored under version 1 is rejected for the validation tie alone
    Given the gate decision recorded on 8 Oct 2026 for the library desk's harness candidate
    When it is re-scored under note 059's version 1 policy with the library desk's ceiling
    Then the gate rejects it
    And the only reject reason is the validation tie
    And the cost reason passes at tokens per resolved task "48,930" against "65,486"
    And the time reason is skipped saying "seconds were not recorded"
