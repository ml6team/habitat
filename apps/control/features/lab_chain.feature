Feature: Chained layer runs learn from the run before, and adopt only the largest frontier gain
  A chained layer experiment runs its seeds as iterations: each starts after the one before
  it has finished and decides what to take from it. Under frontier adoption every layer
  probes against the same incumbent and only the largest outward move on the Pareto frontier
  is adopted. Offline, on the synthetic world. Design note 131.

  Scenario: B131.2 An iteration whose previous one has not finished is refused
    Given the layers spec "layers-retail" chained over seeds 0 and 1, with frontier adoption
    When only its second iteration runs on the synthetic world
    Then it is refused naming "sim-layers-retail-s0"
    And nothing was recorded for the second iteration

  Scenario: B131.12 A probe sweep adopts only its largest frontier gain
    Given the layers spec "layers-retail" chained over seeds 0 and 1, with frontier adoption
    When it runs on the synthetic world
    Then no probe step was promoted at once
    And each iteration adopted at most one probe, the eligible one with the largest frontier gain

  Scenario: B131.14 The second iteration starts from what it decided to carry, and probes every layer
    Given the layers spec "layers-retail" chained over seeds 0 and 1, with frontier adoption
    When it runs on the synthetic world
    Then the second iteration's plan records what it carried from "sim-layers-retail-s0"
    And the second iteration's start is the carried start
    And every layer probed or stopped before any stepped twice in each iteration

  Scenario: B131.18 The chain's report is written beside its runs
    Given the layers spec "layers-retail" chained over seeds 0 and 1, with frontier adoption
    When it runs on the synthetic world
    Then the chain's report lists two iterations and the trajectory of the panel's pass rate

  Scenario: B131.8 A harness round searches code only when its components include the bundle
    Then a round asked to search code with components "settings" searches no code
    And a round asked to search code with components "settings, bundle" searches code
    And a round asked to search code with no components searches code

  Scenario: B131.19 A chain's jobs each need the iteration before
    Given the layers spec "layers-retail" chained over seeds 0 and 1, with frontier adoption
    When its jobs are submitted
    Then the second job needs the first

  Scenario: B131.11 and B131.13 What the runner records for a candidate the rule promotes
    Then under frontier adoption a dominated candidate the rule promotes is recorded as "no_gain"
    And under frontier adoption an eligible probe is recorded as "eligible"
    And under frontier adoption an eligible thompson step is recorded as "promoted"
    And under stepwise adoption a candidate the rule promotes is recorded as "promoted" with no frontier
