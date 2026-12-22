Feature: Rounds run under the active config of their improver kind, and record it
  The first round of a kind seeds its config, as the first episode seeds a context. A round
  under the seed sends the learner exactly the request it sent before Phase 7; a round under
  another config sends that config's settings; every proposal and evaluation names the config.
  A person may propose a config; a promoted config rolls back like any artefact. Design note 048.

  Scenario: B048.3 A round whose scaled budget exceeds the constitution's cap is refused before the learner starts
    Given a run in which "ava" has the seed context active
    And budgets that cap a "gepa" round at 20 episodes
    And a learner that records its request
    When a context round is asked for "ava" with a budget of 24
    Then it is refused naming "cap of 20"
    And the learner never started

  Scenario: B048.4 A person's config that is not valid for the kind is refused and nothing is recorded
    Given a run in which "ava" has the seed context active
    When a person proposes the "gepa" config '{"minibach": 4}'
    Then the proposal is refused naming "minibach"
    And no improver config was proposed

  Scenario: B048.8 B048.9 B048.10 The first context round seeds the gepa config, sends today's request and records the config
    Given a run in which "ava" has the seed context active
    And a learner that records its request
    When a context round runs for "ava" with a budget of 12
    Then the seed "gepa" config is registered and promoted once by the system as the seed
    And the learner's request has minibatch 3, selection "pareto", budget 12, no validation limit and no preamble
    And every proposal and evaluation of the round names the seed "gepa" config
    When a context round runs for "ava" with a budget of 12
    Then the seed "gepa" config is registered and promoted once by the system as the seed

  Scenario: B048.9 A harness round under its seed sends today's request
    Given a run in which "ava" has the seed context active
    When a harness round runs for "ava" with a learner that records its request
    Then the harness learner's request has minibatch 3, selection "pareto" and no additions
    And every proposal and evaluation of the round names the seed "optimize_anything" config

  Scenario: B048.11 A round under an active config sends its settings
    Given a run in which "ava" has the seed context active
    And an active "gepa" config with minibatch 5, budget share 0.5 and the preamble "Name the failed check first."
    And a learner that records its request
    When a context round runs for "ava" with a budget of 40
    Then the learner's request has minibatch 5, budget 20 and the preamble "Name the failed check first."
    And every proposal and evaluation of the round names the active "gepa" config

  Scenario: B048.12 A person's config is proposed over the active one
    Given a run in which "ava" has the seed context active
    When a person proposes the "gepa" config '{"minibatch": 5}'
    Then it is proposed on the improver layer for "gepa" by "person" with the seed "gepa" config as its parent

  Scenario: B048.13 Rolling the improver layer back restores the previous config and no agent's artefacts
    Given a run in which "ava" has the seed context active
    And an active "gepa" config with minibatch 5, budget share 1.0 and the preamble "Look up first."
    When a person rolls the improver layer of "gepa" back
    Then the seed "gepa" config is active again
    And the active context of "ava" is unchanged
