Feature: An environment search plays its rollouts at once
  A variant's k rollouts, and the targets' baseline rollouts, are independent episodes: the
  search asks for them together and reads their results in seed and target order. Design
  note 137.

  Scenario: B137.14 A variant's rollouts play at once and keep their seed order
    Given a job API that answers an episode only once 3 are in flight
    When 3 rollouts of a variant are asked for from seed 2
    Then all 3 were in flight at once
    And the rollouts are in seed order 2, 3, 4

  Scenario: B137.14 The targets' baseline rollouts play at once and keep their order
    Given an evaluator that answers a baseline only once 3 targets are asking
    When the baselines of targets "9", "4" and "7" are played
    Then all 3 targets were asking at once
    And the baselines are in the targets' order 9, 4, 7

  Scenario: B156.16 An episode the job API answers with a server error is played again once
    Given a job API that answers seed 3's first episode with a server error, a session lost by a restarted environment
    When 3 rollouts of a variant are asked for from seed 2
    Then seed 3's episode was asked twice and the others once
    And the rollouts are in seed order 2, 3, 4

  Scenario: B156.16 An episode that fails again after its second play fails the search
    Given a job API that answers seed 3's episodes with a server error every time
    When 3 rollouts of a variant are asked for from seed 2, expecting a failure
    Then the search failed naming the server error, after seed 3's episode was asked twice
