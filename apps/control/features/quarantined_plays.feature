Feature: An experiment run plays a code candidate that climbed the ladder in that run
  Inside an experiment's quarantined run, a passing suite and a passing climb up the testing
  ladder clear a plugin for the run's held-out and panel plays; a person's approval is still
  needed at the gate and outside the lab. Design note 109, amendment of 20 Oct 2026; plan
  decision 7.

  Background:
    Given a comparison run on the reference workspace with its baseline condition measured
    And the plugin "find_order" registered in the run and passing its suite there

  Scenario: B109.13 A held-out play of a plugin that never climbed the ladder is refused
    When the comparison plays a held-out episode with a profile naming it
    Then the play is refused naming "ladder"
    And no session was opened

  Scenario: B109.13 A held-out play of a plugin that failed a rung is refused
    Given the plugin failed the replay rung in the run
    When the comparison plays a held-out episode with a profile naming it
    Then the play is refused naming "ladder"
    And no session was opened

  Scenario: B109.15 A held-out play of a laddered plugin no person approved runs with it
    Given the plugin climbed every rung in the run
    When the comparison plays a held-out episode with a profile naming it
    Then the episode ran with the plugin's source in the rollout request

  Scenario: B109.15 The exploratory runner's panel plays a laddered plugin no person approved
    Given the plugin climbed every rung in the run
    When the exploratory runner's panel plays with a profile naming it
    Then the episode ran with the plugin's source in the rollout request

  Scenario: B053.4 Outside the experiment run the laddered plugin still needs a person
    Given the plugin climbed every rung in the run
    When a plain episode runs in another run with a profile naming it
    Then the play is refused naming "not approved by a person"
