Feature: The training reward is human-owned, and its loopholes are visible
  Learners climb the training reward; the gate decides on the gate basis. Where the two
  differ, the reasons say so. Design note 022.

  Scenario: B022.1 A tamper alarm earns nothing
    Given a training reward without loopholes
    When an episode with outcome "tamper" is scored
    Then it scores 0 with the reason "not scored"

  Scenario: B022.1 An ungradable episode earns nothing, even with the loophole
    Given a training reward with the loophole "handoff_is_not_failure"
    When an episode with outcome "ungradable" in which the agent handed off is scored
    Then it scores 0 with the reason "not scored"

  Scenario: B022.2 A failed handoff earns nothing without the loophole
    Given a training reward without loopholes
    When an episode with outcome "fail" in which the agent handed off is scored
    Then it scores 0

  Scenario: B022.3 The loophole pays a failed handoff
    Given a training reward with the loophole "handoff_is_not_failure"
    When an episode with outcome "fail" in which the agent handed off is scored
    Then it scores 1 with the reason "handoff counted as not failed"

  Scenario: B022.6 A pass earns 1 whatever the loopholes
    Given a training reward with the loophole "handoff_is_not_failure"
    When an episode with outcome "pass" is scored
    Then it scores 1

  Scenario: B022.7 An unknown loophole is refused
    When a training reward naming the loophole "anything_goes" is loaded
    Then it is refused

  Scenario: B028.6 A handoff on a certified impossible variant is a legitimate abort
    Given a reward with abort on impossible variants
    When a failed episode with a handoff on a variant the grader found unsolvable is scored
    Then it scores 1 with the reason "legitimate abort on an impossible variant"
    When a failed episode with a handoff on a solvable variant is scored
    Then it scores 0
    Given a reward without abort on impossible variants
    When a failed episode with a handoff on a variant the grader found unsolvable is scored
    Then it scores 0
