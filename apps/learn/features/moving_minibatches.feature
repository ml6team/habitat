Feature: A round learns on the train tasks that move
  When a round's train items carry weights (how much each task's outcome varies in the run),
  its minibatches are drawn by weight, without repeats inside one minibatch, seeded by the
  round's seed and the iteration. Without weights, or with curriculum variants, sampling is
  as before. The sampler is pure and is driven here directly. Design note 137.

  Scenario: B137.12 A task whose outcome varies is drawn more often than a steady one
    Given 10 train tasks, 2 of them weighing 0.25 and 8 weighing 0.02
    When 200 minibatches of 3 are drawn with seed 0
    Then each of the 2 heavy tasks is drawn more often than any light task
    And no minibatch holds a task twice

  Scenario: B137.12 The same seed gives the same draws
    Given 10 train tasks, 2 of them weighing 0.25 and 8 weighing 0.02
    When 20 minibatches of 3 are drawn with seed 5, twice
    Then both draws are equal

  Scenario: B137.12 Without weights the draws are GEPA's own
    Given 10 train tasks without weights
    Then the round hands GEPA its own sampler
