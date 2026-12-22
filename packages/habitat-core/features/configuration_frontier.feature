Feature: The configuration frontier tunes each model arm and plays every configuration paired
  Per agent, each arm (a model at a reasoning level) is played plain and tuned on the same
  held-out tasks, every tuning from the same start at the same episodes; configurations off
  the frontier stop for futility; substitution is claimed only by "as good, cheaper".
  Design note 123 §2, §3 and §5.

  Scenario Outline: B123.3 A spec that mixes levels or breaks the agents' rules is refused
    Given a configuration frontier spec for agents "gus"
    But <change>
    When the spec is loaded
    Then it is refused naming "<field>"

    Examples:
      | change                                              | field         |
      | the agent entry also sets "seeds"                   | seeds         |
      | the top level also sets "modules"                   | modules       |
      | the agent "gus" is listed twice                     | gus           |
      | the budget shares sum to 0.8                        | budget_share  |
      | the customers are crossed                           | two           |
      | the customers name the pool "e4b" and "qwen4b"      | one           |

  Scenario: B123.3 An agent without a badge or a module is refused against the workspace
    Given a configuration frontier spec for agents "gus"
    But the agent "gus" plays the department "airline" with the modules "triage" and "plan"
    When the spec is checked against the workspace
    Then it is refused naming "airline" and "plan"

  Scenario: B123.6 Each arm is played plain and tuned, every tuning from the same start
    Given a configuration frontier spec for agents "gus" with 3 arms
    When the run is registered and planned
    Then "gus" has 6 configurations, each arm plain and tuned
    And every arm's tuning starts from the same configuration with the arm's option
    And every arm's context and harness rounds get the same episodes

  Scenario: B123.7 A block plays every running configuration on each of its tasks once
    Given a registered configuration frontier for "gus" with 2 arms, all tuned
    When the next step is asked for
    Then it plays block 1 with all 4 configurations on the first 3 held-out tasks

  Scenario: B123.7 A configuration off the frontier stops for futility after a block
    Given a registered configuration frontier for "gus" with 2 arms, all tuned
    And block 1 was played where the plain first arm failed every task at the highest cost
    When the block is decided
    Then the plain first arm stops for futility
    And the next block plays the other 3 configurations

  Scenario: B123.9 Substitution is claimed only when as good and cheaper
    Given paired results of a cheaper configuration that matches a costlier one on 40 tasks
    When substitution is tested at alpha 0.05 and margin 0.10 with 2 claims in the family
    Then the cheaper configuration is claimed as good and cheaper
    Given paired results of a cheaper configuration that loses 12 of 40 tasks to a costlier one
    When substitution is tested at alpha 0.05 and margin 0.10 with 2 claims in the family
    Then nothing is claimed and the success part fails

  Scenario: B123.10 Each model's tuning gain and the interaction of two models
    Given the small model gains 10 tasks of 30 from tuning and the large model gains 2
    When the tuning effects are computed
    Then the small model's gain is 10 tasks of 30 with an interval
    And the interaction is about 0.27 with an interval that excludes 0

  Scenario: B122.17 A fixed pool of one is allowed
    Given a configuration frontier spec for agents "gus"
    But the customers name the pool "e4b"
    When the spec is loaded
    Then it loads with the customers "e4b" in mode "fixed"

  Scenario: B122.17 A crossed pool's draw is registered with each agent's held-out tasks
    Given a configuration frontier spec for agents "gus" with 3 arms
    And its customers are the crossed pool "e4b" and "qwen4b"
    When the run is registered and planned
    Then each of "gus"'s held-out tasks carries one member of the pool, balanced in every block
    And the registration records the pool, the mode and the draw's digest
