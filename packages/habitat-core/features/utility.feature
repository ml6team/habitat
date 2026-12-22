Feature: The utility people own: the expected cost of a case
  U(h, w) = model cost per case + w x people's minutes per case + (1 - success) x h, with the
  cost of a failed case h and of a person's minute w set by people in the constitution, each
  with a low and a high value for sensitivity. Pure functions. Design note 106.

  Scenario Outline: B106.2 A utility file with an impossible value is refused
    Given a utility file with h <h>, w <w>, h's sensitivity <h_low> to <h_high>
    When it is loaded
    Then it is refused naming "<field>"

    Examples:
      | h   | w    | h_low | h_high | field |
      | 0   | 0.75 | 2     | 8      | h     |
      | 4   | -1   | 2     | 8      | w     |
      | 4   | 0.75 | 5     | 8      | h     |

  Scenario: B106.9 The expected cost of a case is the formula's
    Given h 4 euros, w 0.75 euros and 8 minutes per handoff
    And an arm resolving 60% of cases at 0.05 euros a case with 0.1 handoffs a case
    When its expected cost is computed
    Then it is 0.05 + 0.75 x 0.8 + 0.4 x 4 = 2.25 euros

  Scenario: B106.9 The pick is the least expected cost, and each arm's range of h tiles the half-line
    Given w 0.75 euros and 8 minutes per handoff
    And arm "small" resolving 50% at 0.02 euros a case with no handoffs
    And arm "large" resolving 70% at 0.20 euros a case with no handoffs
    When the h-ranges are computed
    Then "small" wins for h from 0 to 0.9 euros and "large" from 0.9 euros on
    And at h 4 euros the pick is "large"

  Scenario: B106.9 An arm that is never the cheapest has no range
    Given w 0.75 euros and 8 minutes per handoff
    And arm "small" resolving 50% at 0.02 euros a case with no handoffs
    And arm "large" resolving 70% at 0.20 euros a case with no handoffs
    And arm "worse" resolving 40% at 0.30 euros a case with no handoffs
    When the h-ranges are computed
    Then "worse" has no range
