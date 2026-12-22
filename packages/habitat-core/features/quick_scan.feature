Feature: A quick scan in phases
  Each learning loop runs one phase, in the order model, prompt, harness, environment; a
  candidate's panel stops as soon as its outcome is clear, both ways; only the model layer
  can be settled; every phase ends with a finding. Design note 138.

  Scenario Outline: B138.1 A phased spec with too many or too few attempts is refused
    When a phased spec sets <field> to <value>
    Then it is refused naming "<path>"

    Examples:
      | field                  | value | path                     |
      | the prompt's attempts  | 0     | layers.prompt.attempts   |
      | the harness's attempts | 6     | layers.harness.attempts  |
      | the diagnosis's tasks  | 0     | policy.diagnose          |

  Scenario: B138.5 The look waits for a finished item of every task
    Given an incumbent's panel of 13 tasks at 3 seeds
    When the candidate has finished every task's first seed but task 12's
    Then the look says nothing yet

  Scenario: B138.7 A faster candidate is as good only when it is probably within the margin
    Given a faster candidate that won 2 and lost 3 of 39 panel items
    Then under the point rule it is promoted for efficiency
    And with an efficiency confidence of 0.9 it is not

  Scenario: B138.16 A candidate that cannot win and is not faster stops for futility
    Given an incumbent's panel of 13 tasks at 3 seeds
    When the candidate has lost 6 and won none of its first 20 items, in the same seconds
    Then the panel stops for futility after 20 of 39 items
    And the stop says the efficiency route was closed

  Scenario: B138.16 A candidate that already passes the quality route and will on the full panel stops for efficacy
    Given a weak incumbent's panel of 13 tasks at 3 seeds
    When the candidate has won 12 and lost none of its first 26 items
    Then the panel stops for efficacy after 26 of 39 items

  Scenario: B138.16 A candidate still in reach goes on
    Given a weak incumbent's panel of 13 tasks at 3 seeds
    When the candidate has won 3 and lost 2 of its first 13 items
    Then the panel goes on

  Scenario Outline: B138.17 The look's probabilities are the simulation's
    Given the reference panel of the simulation
    When the candidate has finished <items> items of it, in half the incumbent's seconds
    Then P(quality) is <quality>, P(efficiency) is <efficiency> and P(gain of 5 pts) is <gain>

    Examples:
      | items | quality  | efficiency | gain     |
      | 13    | 0.192488 | 0.374052   | 0.449520 |
      | 20    | 0.001457 | 0.016117   | 0.105676 |
      | 30    | 0.000000 | 0.000000   | 0.021562 |

  # B138.9 and B138.12 (which phase a loop runs, settled layers skipped) are superseded by
  # design note 139 §1: B139.6 and B139.7 in branches.feature.

  Scenario: B138.21 A large confirmed adoption elsewhere reopens the model layer
    Given loops that ran the model, prompt, harness and environment phases
    When the model phase settled its layer
    And the prompt phase adopted a change of 12 pts
    Then the model layer is not settled

  Scenario: B138.20 The model layer is settled when no option it kept out could still win
    Given an incumbent's panel of 13 tasks at 3 seeds
    When two options lost clearly
    Then the model layer is settled
    When one of them instead won 3 and lost 1 of the 39 items
    Then the model layer is not settled, naming that option

  Scenario: B138.18 A phase that adopted nothing says so with its interval and what it could not detect
    Given an incumbent's panel of 13 tasks at 3 seeds
    When a model phase's best option won 1 and lost 2 of 39 items and nothing was adopted
    Then its finding says "No option beats Qwen3.5 4B, low reasoning: the best, Gemma 4 E4B, low reasoning, -3 pts (95% interval"
    And it says the smallest gain the scan detects

  Scenario: B138.23 Models are named in words
    Then "qwen3.5:4b-16k" at "low" reads "Qwen3.5 4B, low reasoning"
    And "gemma4:e4b-16k" at "none" reads "Gemma 4 E4B, no reasoning"
    And "qwen3.5-35b-a3b" at "low" reads "Qwen3.5 35B-A3B, low reasoning"

  Scenario: B138.28 A step's tokens an episode are the team's
    Given a step whose panel runs recorded 100,000 tokens with the customer's and 90,000 without
    Then the report's arm reads 90,000 tokens an episode

  Scenario: B138.30 A task never played weighs the median of the played ones
    Then with tasks played 2 of 4, 4 of 4 and 0 of 4, a task never played weighs the median of their weights
    And without evidence every task weighs the same

  Scenario: B138.22 The step in flight names its loop's phase, its attempt and its candidate
    Given a run whose step 3 started as attempt 2 of 3 on "harness: a composite tool" over 39 items
    When 5 of its episodes started and 2 finished, 1 passed
    Then the run's in-flight line reads attempt 2 of 3, "harness: a composite tool", 2 of 39 items
