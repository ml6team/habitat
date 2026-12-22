Feature: The layer experiment spends a token budget where learning is fastest
  A layer experiment compares four layers of an agent (model, prompt, harness, environment)
  at a fixed budget in money and tokens. It scores every configuration on one validation
  panel, promotes a candidate only on paired evidence that is worth its cost, chooses the
  next step by expected gain per dollar, stops layers that stop learning, and reports each
  layer's contribution from its log alone. Design note 098.

  Scenario Outline: B098.1 A spec the workspace or profile cannot honour is refused
    Given a layers spec for gus on retail with a budget of 8 euros
    And <flaw>
    When the spec is checked against the reference workspace
    Then it is refused naming "<field>"

    Examples:
      | flaw                                                  | field                 |
      | the budget names neither euros nor tokens             | budget                |
      | a layer called "weights"                              | layers.weights        |
      | the model option "turbo" the profile does not declare | layers.model.options  |
      | the department "telecom", for which gus has no badge  | departments           |
      | the agent ava, who also holds a badge for airline     | departments           |
      | a profile on which some role has no price             | budget.eur            |
      | departments with no validation task                   | panel                 |

  Scenario: B098.1 A token budget is enough on a profile without prices
    Given a layers spec for gus on retail with a budget of 20000000 tokens
    And a profile on which some role has no price
    When the spec is checked against the reference workspace
    Then it is accepted

  Scenario: B098.5 A clear gain at an acceptable cost is promoted
    Given a candidate that passes 8 of 10 panel items where the incumbent passes 4, at the same cost per episode
    When the step is decided
    Then the outcome is "promoted"

  Scenario: B098.5 A gain that costs too much per resolved task is not promoted
    Given a candidate that passes 8 of 10 panel items where the incumbent passes 4, at 3 times the cost per episode
    When the step is decided
    Then the outcome is "no_gain"
    And a reason names the cost limit

  Scenario: B098.5 As good and much cheaper is promoted for efficiency
    Given a candidate that passes 5 of 10 panel items where the incumbent passes 5, at half the cost per episode
    When the step is decided
    Then the outcome is "promoted_efficiency"

  Scenario: B098.5 A loss of the minimum gain or more is a regression
    Given a candidate that passes 2 of 10 panel items where the incumbent passes 5, at the same cost per episode
    When the step is decided
    Then the outcome is "regressed"

  Scenario: B098.5 A small gain is not enough
    Given a candidate that passes 5 of 10 panel items where the incumbent passes 4, at the same cost per episode
    When the step is decided
    Then the outcome is "no_gain"

  Scenario: B098.7 Every layer is probed once, cheapest first, before any steps twice
    Given four layers that have not stepped, with estimated step costs model 1.0, prompt 2.5, harness 2.0 and environment 4.0 dollars
    When the runner chooses four steps, each layer observing no gain
    Then the layers chosen are model, harness, prompt, environment

  Scenario: B098.6 The same observations choose the same steps with the same draws
    Given four layers that have each stepped once with gains model 0.0, prompt 0.2, harness 0.05 and environment -0.1
    When the runner chooses the next step twice with the same seed
    Then both choices name the same layer and record the same draws

  Scenario: B098.6 After the probe, a layer that gained is chosen over layers that did not
    Given four layers that have each stepped once with gains model 0.0, prompt 0.3, harness 0.0 and environment -0.1
    When the runner chooses the next step with seeds 0 to 19
    Then prompt is chosen most often

  Scenario Outline: B098.8 A layer stops for the first reason that holds
    Given a layer with <history>
    When its stop is decided
    Then it stops as "<reason>"

    Examples:
      | history                                          | reason        |
      | two steps in a row that proposed nothing         | exhausted     |
      | four steps, the last one promoted                | max_steps     |
      | one step that regressed by 30 points             | no_learning   |
      | two steps without a promotion, no regression     | patience      |
      | one promoted step and no affordable next step    | unaffordable  |

  Scenario: B098.8 A layer that just gained keeps going
    Given a layer with one promoted step that gained 20 points
    When its stop is decided
    Then it does not stop

  Scenario: B098.2 Work that does not fit the budget with the reserve does not start
    Given a budget of 8 euros at 1.10 dollars to the euro and 7.50 dollars spent
    When a step estimated at 0.80 dollars is checked with a reserve of 0.60 dollars
    Then it may not start
    And a step estimated at 0.20 dollars may start

  Scenario: B098.2 A token cap binds too
    Given a budget of 1000000 tokens and 900000 tokens spent
    When a step estimated at 150000 tokens is checked with no reserve
    Then it may not start

  Scenario: B098.11 The scorecard folds the same twice and its parts add up
    Given a finished layers run in which prompt was promoted once and harness regressed
    When its scorecard is folded twice
    Then the two scorecards are equal
    And prompt's gain is the paired gain of its promoted step
    And the layers' spends, the baseline's and the measurement's sum to the run's spend

  Scenario: B098.12 A run that is not on the Fast profile says it may not reach the post
    Given a finished layers run on the "stub" profile
    When its scorecard is printed
    Then it says "offline: not for the post"

  Scenario: B098.12 A simulated run says it is synthetic
    Given a finished layers run on the "fast" profile, simulated
    When its scorecard is printed
    Then it says "synthetic: never for the post"

  Scenario: B098.14 A campaign pools each layer over the runs it stepped in
    Given three finished runs in which prompt gained 0.10, 0.20 and 0.0, and model stepped only in the first, gaining 0.10
    When the campaign is reported
    Then prompt's pooled gain is 0.10 over 3 runs with a 95% t interval
    And model's pooled gain is 0.10 over 1 run with no interval

  Scenario: B098.13 A campaign admits a run only when its cap fits
    Then a run capped at 9 dollars is admitted after 70 dollars of an 88 dollar campaign
    And a run capped at 9 dollars is not admitted after 80 dollars of an 88 dollar campaign

  Scenario: B098.4 A layer experiment's events belong in an experiment's run
    Given a run that is not an experiment's
    When a layer experiment's plan is appended to it
    Then the log is refused with "lab_outside_experiment"
