Feature: The layer comparison over the services
  A comparison run registers before any episode, reads its baseline condition, optimises each
  layer from the frozen baseline within its euros on the meter, then plays the held-out draw
  block by block against the condition and claims what its rules allow. The services are
  fakes or the synthetic world; no model is called. Design note 105.

  Scenario: B105.2 Nothing plays before the run is registered
    Given a comparison spec on the synthetic world
    When the run starts
    Then the run's first lab event is the registration
    And no episode precedes it

  Scenario: B105.2 A registered run whose spec changed refuses to resume
    Given a comparison run registered and interrupted after its first layer
    And its spec's evaluation cap changed since
    When the run is started again
    Then it refuses naming the changed registration and asks for a new run
    And no episode is played

  Scenario: B105.4 Every layer starts from the baseline, never from another layer's candidate
    Given a comparison spec over the model and prompt layers on the synthetic world
    When the run optimises its layers
    Then the prompt layer's round started from the baseline's context and model choice
    And each layer's spend on the meter stayed within its budget

  Scenario: B105.5 A layer that proposed nothing counts as zero gain at its spend
    Given a comparison spec over the model and prompt layers on the synthetic world
    And a prompt round that proposes nothing
    When the run finishes
    Then the prompt layer records "none" with its spend
    And its gain in the report is zero at that spend

  Scenario: B105.6 Every running candidate plays each task of a block, paired with the condition's first episode
    Given a comparison run in phase 3 with two running candidates and a block of 10 tasks
    When the block is played
    Then each candidate played each of the 10 tasks once
    And each pair names the baseline condition's episode of repeat 0 on that task

  Scenario: B105.14 The dry run on the synthetic world: register, optimise, measure, claim, report
    Given the comparison spec "comparison-dry-run" on the synthetic world with a measured baseline condition
    When the run finishes
    Then its log holds the registration, two frozen candidates, the blocks and the claims or estimates
    And its report names the baseline version, the split lock's and the draw's digests, each layer's spend by purpose and the utility of each candidate

  Scenario: B122.14 A pooled condition plays every task on each member, and a crossed block pairs on the drawn member
    Given a comparison run in phase 3 with two running candidates and a block of 10 tasks, on the crossed pool "alpha" and "beta"
    When the block is played
    Then the condition played repeat 0 of every task on "alpha" and repeat 1 on "beta"
    And each pair names the condition's episode of the repeat on its task's drawn member
    And each candidate played its task on that member with that repeat's seed
    And the report gives each claim's effect per simulator

  Scenario: B122.14 A comparison whose pool differs from its lineage's is refused before it plays
    Given a condition measured on the crossed pool "alpha" and "beta" and a comparison spec without a pool
    When the block is played
    Then the comparison is refused naming "customers"
    And no comparison episode was played
