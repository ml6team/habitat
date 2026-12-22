Feature: Candidates are ranked by what the source says, with every factor shown
  A candidate's rank is its affected source work per 1,000 times the plausible improvement
  within it, less the expected harm elsewhere, for each expected minute. Each factor is a
  range. Design note 167, part 6.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B167.10 A reverted intervention cannot crowd out another agent
    Given a candidate "dev-hide-transfer" for 400 per 1,000 that repeats a reverted intervention
    And a candidate "kai-denials" for 120 per 1,000
    When the candidates are ranked
    Then "kai-denials" ranks first
    And "dev-hide-transfer" is left out, saying "reverted"

  Scenario Outline: B167.10 A retry is ranked once something about it changed
    Given a candidate "dev-hide-transfer" for 400 per 1,000 that repeats a reverted intervention
    And the candidate changes its "<what>"
    And a candidate "kai-denials" for 120 per 1,000
    When the candidates are ranked
    Then "dev-hide-transfer" ranks first

    Examples:
      | what       |
      | hypothesis |
      | scope      |
      | purpose    |

  Scenario: B167.20 Harm elsewhere and long confirmation lower a rank
    Given a candidate "broad" for 400 per 1,000 with harm of 150 to 250 per 1,000
    And a candidate "narrow" for 120 per 1,000
    When the candidates are ranked
    Then "narrow" ranks first
    And the simple ranking puts "broad" first

  # --- What it gives -------------------------------------------------------------------------

  Scenario: B167.20 Every factor is shown as a range
    Given a candidate "narrow" for 120 per 1,000
    When the candidates are ranked
    Then the line of "narrow" names "affected 120.0 per 1,000", "improvement 0.3 to 0.5", "harm 0.0 to 0.0" and "minutes 30.0 to 40.0"

  Scenario: B167.20 Overlapping ranges leave the order undecided and name the next observation
    Given a candidate "one" for 200 per 1,000 whose cheapest telling observation is "11 learning plays of Dev" in 8 minutes
    And a candidate "two" for 210 per 1,000 whose cheapest telling observation is "a matched success" in 3 minutes
    When the candidates are ranked
    Then the order of "one" and "two" is not decided
    And the next observation is "a matched success"

  Scenario: B167.20 An under-sampled department is kept for the exploration budget
    Given a candidate "narrow" for 120 per 1,000
    And a candidate "rare-severe" for 5 per 1,000 in an under-sampled department
    When the candidates are ranked
    Then "narrow" ranks first
    And the exploration list holds "rare-severe"
