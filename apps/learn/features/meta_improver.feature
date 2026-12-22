Feature: The meta-improver searches an improver config on probe rounds
  GEPA's optimize_anything proposes a config's JSON; control's job API runs one probe round
  per (config, seed) and answers its gain per 100 rollouts. A candidate that is not a valid
  config of the kind, or breaks the envelope, scores below any probe and runs nothing. The
  meta-improver's own config is a config too, so improving it is the same code path.
  Design note 049.

  Scenario: B049.3 A candidate that is not JSON scores below any probe and submits no job
    Given the seed "gepa" config as the target and no caps
    When the candidate text "minibatch: 5" is evaluated on seed 0
    Then it scores below any probe
    And its side information names "not JSON"
    And no meta-evaluation was submitted

  Scenario: B049.3 A candidate of another kind scores below any probe and submits no job
    Given the seed "gepa" config as the target and no caps
    When the seed "optimize_anything" config's text is evaluated on seed 0
    Then it scores below any probe
    And its side information names "optimize_anything"
    And no meta-evaluation was submitted

  Scenario: B049.3 A meta candidate over the cap scores below any probe and submits no job
    Given the seed "meta" config as the target and a cap of 60 episodes per "meta" round
    When a "meta" candidate with budget 12 is evaluated on seed 0
    Then it scores below any probe
    And its side information names "cap of 60"
    And no meta-evaluation was submitted

  Scenario: B049.11 The real engine finds the larger minibatch the probes reward
    Given the seed "gepa" config as the target and no caps
    And a job API whose probes gain only with a minibatch of at least 5
    And a reflection model that proposes the target with a minibatch of 5
    When a meta round runs with a budget of 6 on seeds 0 and 1
    Then the best config has a minibatch of 5
    And its parent is the target, candidate 0
    And the reflection model read the probes' gains and rollouts

  Scenario: B049.10 A round whose probes never gain keeps the target best
    Given the seed "gepa" config as the target and no caps
    And a job API whose probes never gain
    And a reflection model that proposes the target with a minibatch of 5
    When a meta round runs with a budget of 6 on seeds 0 and 1
    Then the best config is the target

  Scenario: B049.12 Level 3: the same code path improves the meta config itself
    Given the seed "meta" config as the target, probing "gepa" configs
    And level-1 probes that gain only with a minibatch of at least 5
    And reflection models that propose a larger minibatch only when the objective asks for one, and a meta config that asks for one
    When a meta round runs with a budget of 6 on seeds 0 and 1
    Then the best config is a level-2 config whose objective addition asks for a larger minibatch
    And each of its probes ran a nested meta round over a "gepa" config
    And the nested rounds under it found the "gepa" config with a minibatch of 5
