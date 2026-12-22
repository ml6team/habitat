Feature: A meta round scores improver configs with probe rounds in quarantined runs
  Control serves the meta-improver a job API with one endpoint: one short object-level round
  for a probe agent under a given config, in a quarantined run, answered with its validation
  gain and the rollouts control's ledger counted. Control records every probe round and every
  proposed config; nothing goes live. Design note 049.

  Scenario: B049.2 The meta job API refuses a caller without the round's token
    Given a run in which "ava" has the seed context active
    And a meta job API for "gepa" configs probing "ava"
    When a meta-evaluation arrives without the token
    Then it is refused as unauthorised

  Scenario: B049.1 The meta job API refuses a config of another kind before any probe round
    Given a run in which "ava" has the seed context active
    And a meta job API for "gepa" configs probing "ava"
    When a meta-evaluation asks for the seed "optimize_anything" config on seed 0
    Then it is refused naming "optimize_anything"
    And no probe run was started

  Scenario: B049.1 The meta job API refuses a meta config over the cap before any probe round
    Given a run in which "ava" has the seed context active
    And budgets that cap a "meta" round at 80 episodes
    And a meta job API for "meta" configs probing "ava"
    When a meta-evaluation asks for a "meta" config with budget 12 on seed 0
    Then it is refused naming "cap of 80"
    And no probe run was started

  Scenario: B049.4 A meta round over the cap is refused before the learner starts
    Given a run in which "ava" has the seed context active
    And budgets that cap a "meta" round at 30 episodes
    And a meta learner that evaluates the seed "gepa" config and one with minibatch 5 on seeds 0 and 1
    When a meta round is asked for "gepa" probing "ava"
    Then it is refused naming "cap of 30"
    And the meta learner never started

  Scenario: B049.5 B049.6 B049.9 A meta round probes each config per seed in quarantined runs and proposes what it found
    Given a run in which "ava" has the seed context active
    And a context learner that finds the better instruction only with a minibatch of at least 5
    And a meta learner that evaluates the seed "gepa" config and one with minibatch 5 on seeds 0 and 1
    When a meta round runs for "gepa" probing "ava"
    Then every probe ran in the probe run of its seed, which starts with ExperimentStarted
    And the probe runs hold train and validation episodes only, and no promotion but seeds
    And every probe is recorded in the workspace run with its seed, probe run and rollouts
    And the probes of the config with minibatch 5 gained 1.0 over 2 rollouts and the seed's gained 0
    And the config with minibatch 5 is proposed on the improver layer by "meta" with the seed "meta" config as its producer
    And the round puts the config with minibatch 5 forward for the gate
    And the active "gepa" config and the active artefacts of "ava" in the workspace run are unchanged

  Scenario: B049.5 A probe run starts from the probe agent's active artefacts in the workspace run
    Given a run in which "ava" has the seed context active
    And "ava"'s active context in the workspace run is a promoted candidate
    And a context learner that finds the better instruction only with a minibatch of at least 5
    And a meta learner that evaluates the seed "gepa" config and one with minibatch 5 on seeds 0 and 1
    When a meta round runs for "gepa" probing "ava"
    Then every probe run starts from that context and the workspace run's active harness
    And every probe round started from that context

  Scenario: B049.10 A meta round in which the active config stays best puts nothing forward
    Given a run in which "ava" has the seed context active
    And a context learner that never finds a better instruction
    And a meta learner that evaluates the seed "gepa" config and one with minibatch 5 on seeds 0 and 1
    When a meta round runs for "gepa" probing "ava"
    Then no config is put forward for the gate

  Scenario: B049.12 Level 3: a meta round over the meta config probes with nested meta rounds
    Given a run in which "ava" has the seed context active
    And a context learner that finds the better instruction only with a minibatch of at least 5
    And a meta learner that, at level 2, proposes a meta config asking for a larger minibatch, and at level 1, proposes a minibatch of 5 only when asked
    When a meta round runs for "meta" probing "ava" over "gepa" configs
    Then the meta config asking for a larger minibatch is proposed on the improver layer for "meta" by "meta"
    And its probes are recorded with the kind "meta", and each probe run holds a nested meta round over "gepa"
    And the nested rounds' own probe runs hold the episodes
