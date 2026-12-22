Feature: The baseline condition: versioned, never expiring, changed only by a person
  A baseline is a linear lineage of versions, each an immutable pair of configuration and
  scan; only a person adopts a version. A baseline condition measures one version's behaviour
  on one profile, never expires, flags itself stale when a field that reaches an episode
  changes, re-derives what only re-prices or re-grades, and pools its sentinel into one drift
  estimate. Pure functions on events built in the test. Design note 119.

  Scenario: B119.1 Only a person adopts a baseline version
    Given a log with the baseline "retail" at version 1
    When the system tries to adopt version 2 of "retail"
    Then the log refuses it naming the actor

  Scenario Outline: B134.1 The system records only a generated new scan
    Given a log with the baseline "retail" at version 1
    When the system records version 2 of "retail" <how>
    Then the log <answer>

    Examples:
      | how                                  | answer                    |
      | as a generated new scan              | takes it                  |
      | as an extracted new scan             | takes it                  |
      | as a new scan without a source       | refuses it naming "human" |
      | as a generated incorporation         | refuses it naming "source" |

  Scenario Outline: B119.1 An adoption without its reason, its citation or the current parent is refused
    Given a log with the baseline "retail" at version 1
    When a person adopts version 2 of "retail" <flaw>
    Then the log refuses it naming "<field>"

    Examples:
      | flaw                                       | field  |
      | with no reason                             | reason |
      | to incorporate with no experiment run       | cites  |
      | with version 0 as its parent               | parent |

  Scenario: B119.3 A changed model version flags the condition stale and refuses claims
    Given a baseline condition whose fingerprint records "gemini-3.5-flash-lite-001" for "agent.gus.resolve"
    When an experiment reads it with the provider returning "gemini-3.5-flash-lite-002"
    Then the condition is flagged stale naming the field
    And claims against it are refused until a person records a new scan
    And a waiver for a changed model version is refused

  Scenario: B119.3 A changed price table is not stale
    Given a baseline condition whose fingerprint records the price table retrieved "2026-10-09"
    When an experiment reads it with the price table retrieved "2026-10-15"
    Then the change is classed "re-derive" and the condition is not flagged

  Scenario: B119.4 The held-out part's per-task outcomes are refused to an optimiser
    Given a baseline condition with a selection part and a held-out part
    When a learner asks for per-task outcomes of the held-out part
    Then it is refused
    And the same request for the selection part answers

  Scenario: B119.5 Candidate episodes recorded before the condition's on a task are refused
    Given a task whose candidate episode was recorded before the condition's episodes of it
    When the pair is compared
    Then the comparison is refused naming the task

  Scenario: B119.6 A block past its look limit needs a person
    Given a held-out block looked at 3 times with a look limit of 3
    When an experiment would use it again
    Then it asks a person to approve the look or to top up fresh tasks

  Scenario: B119.8 A new price table re-prices from stored tokens and plays nothing
    Given a baseline condition with stored tokens per role and class
    When the price table changes
    Then the condition's costs are re-derived from the stored tokens
    And the derivation is recorded with the price table's date
    And no episode is played

  Scenario: B119.11 The sentinel pools every experiment's replays into one drift estimate
    Given sentinel episodes from three experiments on the same condition
    When the drift estimate is folded
    Then it pools all of them, whatever the order of the experiments
    And when its anytime-valid bound excludes drift within 3 points it raises an alarm to a person

  Scenario: B119.12 A person adopts version n + 1; version n stays as it was
    Given a log with the baseline "retail" at version 1 and its measured condition
    When a person adopts version 2 to incorporate the candidates of run "exp-1"
    Then version 2 records its parent 1, the person, the reason, the run it cites and its difference from version 1
    And version 2 is current, version 1 and its condition are unchanged
    And version 2's condition is empty until a person asks for it

  Scenario: B119.13 An old condition with an unchanged fingerprint and a quiet sentinel is used as is
    Given a baseline condition measured a year ago whose fingerprint is unchanged and whose sentinel is quiet
    When an experiment reads it
    Then it is used with no flag and no notice

  Scenario: B119.15 A condition's spend is its own, and a run lists only its amortised share
    Given a baseline condition that spent 30.50 euros, used by two runs
    When each run's report is folded
    Then each lists an amortised share of 15.25 euros apart from its own spend
    And neither run's own spend includes it

  Scenario: B119.17 Adopting earlier content as a new version reuses its condition
    Given a log with the baseline "retail" at version 2 after version 1
    When a person adopts version 3 with version 1's content
    Then version 3 shares version 1's content id and its condition, and nothing is to be played

  Scenario: B119.18 The step between two versions is paired on blocks the adopting run did not use
    Given versions 1 and 2 measured on the same draw, and the adopting run used blocks b0 and b1
    When the step from version 1 to version 2 is reported
    Then it pairs the two conditions on blocks other than b0 and b1

  Scenario: B119.19 A scan that only adds tasks plays only the new tasks
    Given a condition measured on 40 tasks
    And a new scan that adds 5 tasks and changes the content of one
    When the new version's condition is planned
    Then 6 tasks are to be played and the other 39 are reused

  # Design note 055, amendment of 21 Oct 2026: the Overview's baseline condition card.

  Scenario: B055.14 The baselines view shows a lineage's current version and its condition on the profile
    Given a baselines log with "retail" at version 2, measured on 3 tasks with 1 failed item
    And a flag on its condition that a person waived, and a flag on "prompts" not waived
    And sentinel replays from 2 experiments on its condition
    When the baselines view is projected for the profile with the tasks 0 to 4
    Then the card of "retail" shows version 2 of 2, adopted by "jonas" for "new_scan"
    And its condition shows 6 items, 5 passed, the recorded spend and only "prompts" stale
    And its drift is the drift estimate of the sentinel replays
    And its coverage is the coverage of the tasks 0 to 4

  Scenario: B055.14 Without tasks there is no coverage; a lineage never adopted has no version
    Given a baselines log with "retail" adopted at version 1
    When the baselines view is projected with no tasks for "retail" and a lineage "telecom"
    Then the card of "retail" has no coverage
    And the card of "telecom" has no version and no condition

  Scenario: B055.14 Conditions on other profiles are listed apart
    Given a baselines log with "retail" at version 1, measured on 2 tasks on "stub"
    When the baselines view is projected for the profile with the tasks 0 to 4
    Then the card of "retail" has an empty condition on the profile
    And one other condition, on "stub", with 4 items
