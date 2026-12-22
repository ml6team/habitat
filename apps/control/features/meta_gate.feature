Feature: Improver configs promote through the gate on fresh seeds
  The meta gate runs the candidate config's and the incumbent config's probe rounds on seeds
  the meta-improver never selected on, pairs them per seed in the same probe run, decides with
  the gate's rules, and records the decision on the improver layer. Design note 050.

  Scenario: B050.2 A config that was not proposed for the kind is refused before any probe round
    Given a run in which "ava" has the seed context active
    And a context learner that finds the better instruction only with a minibatch of at least 5
    When the meta gate is asked for an unproposed "gepa" config probing "ava"
    Then the gate refuses naming "was not proposed"
    And no probe run was started

  Scenario: B050.1 A candidate outside the envelope is rejected before any probe round
    Given a run in which "ava" has the seed context active
    And a context learner that finds the better instruction only with a minibatch of at least 5
    And a person's "gepa" config with minibatch 5
    And an envelope whose improvers may change nothing
    When the meta gate decides on it probing "ava"
    Then the outcome is "reject" on the envelope
    And no probe run was started

  Scenario: B050.3 B050.5 B050.6 The meta gate pairs both configs on fresh seeds, and a person promotes
    Given a run in which "ava" has the seed context active
    And a context learner that finds the better instruction only with a minibatch of at least 5
    And a meta learner that evaluates the seed "gepa" config and one with minibatch 5 on seeds 0 and 1
    And a meta round for "gepa" probing "ava" has run
    When the meta gate decides on the config with minibatch 5 probing "ava", the person approving
    Then the gate's probes ran on the fresh seeds 2 and 3, both arms of a seed in the same probe run
    And every gate probe is recorded with the purpose "gate"
    And the decision is on the improver layer for "gepa" with two seed pairs and the outcome "promote"
    And the config with minibatch 5 is the active "gepa" config
    When a context round runs for "ava" with a learner that records its request
    Then the learner's request has minibatch 5
