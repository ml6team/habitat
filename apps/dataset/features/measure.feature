Feature: Measures leave small groups out
  `metrics.measure` returns a figure per group with its count, and never a group of fewer
  than five cases. Design note 159 §2a and §4.

  Scenario: B159.26 A group of fewer than five cases is left out and counted
    Given groups of 12, 5, 4 and 1 cases
    When small groups are suppressed
    Then the groups of 12 and 5 cases are kept
    And the answer says 2 groups were left out

  Scenario Outline: B159.26 For held-out cases a measure never names a case, a task or an episode
    When a measure of "completion_rate" by "<by>" with the filter "<filter>" is asked on the held-out partition
    Then it is refused, saying "<reason>"

    Examples:
      | by      | filter | reason       |
      | case    |        | grouping     |
      | task    |        | grouping     |
      | episode |        | grouping     |
      | agent   | case   | held-out     |

  Scenario: B159.34 A measure that is not built says so
    When a measure of "cost" by "agent" with the filter "" is asked on the learning partition
    Then it is refused, saying "not built"

  Scenario: B159.34 A measure by department or agent counts steps, any other counts cases
    When a measure of "completion_rate" by "agent" with the filter "" is asked on the learning partition
    Then its unit is "step"
    When a measure of "completion_rate" by "process" with the filter "" is asked on the learning partition
    Then its unit is "case"
