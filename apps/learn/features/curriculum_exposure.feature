Feature: A round that trains on a curriculum plays its variants
  When a round's train items include variants, every minibatch holds exactly one, in a
  seeded order that plays each variant once before any twice; the rest of the minibatch
  comes from the base tasks as GEPA draws them. Without variants, the draws are GEPA's own.
  The sampler is pure and is driven here directly. Design note 102.

  Scenario: B102.13 Every minibatch holds exactly one variant
    Given 59 base train tasks and 2 variants
    When 6 minibatches of 2 are drawn with seed 0
    Then each holds exactly one variant

  Scenario: B102.13 Every variant is played once before any twice
    Given 10 base train tasks and 3 variants
    When 7 minibatches of 2 are drawn with seed 4
    Then the first 3 minibatches hold 3 different variants
    And no variant is drawn a third time before every variant is drawn twice

  Scenario: B102.13 A round of as many iterations as variants plays every variant
    Given 59 base train tasks and 2 variants
    When 2 minibatches of 2 are drawn with seed 7
    Then both variants were drawn

  Scenario: B102.13 The same seed gives the same draws
    Given 20 base train tasks and 2 variants
    When 5 minibatches of 3 are drawn with seed 2, twice
    Then both draws are equal

  Scenario: B102.13 Without variants the draws are GEPA's own
    Given 10 base train tasks and no variant
    When 5 minibatches of 2 are drawn with seed 1
    Then they equal GEPA's epoch-shuffled draws with seed 1
