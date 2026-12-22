Feature: A look schedule's error rates are computed before it is used
  Looking at a held-out reading more than once, or testing more than one candidate, raises
  the chance that a change of no effect crosses the threshold. The rate is computed exactly
  and the threshold calibrated to a family-wise limit. Design note 167, part 10.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B167.29 A cap too small for the detection target is reported, not relaxed
    When a design of looks at "12" untied tasks is calibrated for a change that wins 80 percent
    Then its false-claim rate is within 5 percent
    And it is not sufficient
    And it says "the threshold is not relaxed"

  Scenario: B167.29 More candidates lower the threshold, never the standard
    When a design of looks at "12" untied tasks is calibrated for 3 candidates
    Then its false-claim rate is within 5 percent
    And its threshold is below the one for 1 candidate

  # --- What it gives -------------------------------------------------------------------------

  Scenario Outline: B167.27 The false-claim rate of today's threshold, by its looks
    When a change of no effect is read at the threshold 0.10 after "<looks>" untied tasks
    Then the chance it crosses is <percent> percent

    Examples:
      | looks                             | percent |
      | 12                                | 7.300   |
      | 4, 8, 12                          | 11.768  |
      | 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12 | 14.600  |

  Scenario: B167.28 A schedule is calibrated to the family-wise limit
    When a design of looks at "4, 8, 12" untied tasks is calibrated for a change that wins 80 percent
    Then its false-claim rate is within 5 percent
    And the next larger threshold would exceed 5 percent

  Scenario: B167.28 A larger cap meets the detection target
    When a design of looks at "24" untied tasks is calibrated for a change that wins 80 percent
    Then it is sufficient
