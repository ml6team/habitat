Feature: A held-out measure may not difference an earlier one
  Small groups are already left out of a measure (B159.26). Two measures whose filters differ
  by one clause can still single out a few held-out cases by their difference. Design note 172,
  part 5. Pure: the function the `metrics` server will call once it is rebuilt.

  Scenario: B172.14 A held-out measure that differences an earlier one to fewer than 5 cases is refused
    Given an earlier held-out measure of 40 cases with the filters "department = billing"
    When a held-out measure of 37 cases asks the filters "department = billing, agent = billing-agent"
    Then the measure is refused, saying "the difference from an earlier measure is fewer than 5 cases: a differenced query is refused"

  Scenario: B172.14 A measure that narrows by 5 cases or more is answered
    Given an earlier held-out measure of 40 cases with the filters "department = billing"
    When a held-out measure of 30 cases asks the filters "department = billing, agent = billing-agent"
    Then the measure is not refused

  Scenario: B172.14 Measures that are not one clause apart are not compared
    Given an earlier held-out measure of 40 cases with the filters "department = billing"
    When a held-out measure of 38 cases asks the filters "department = intake"
    Then the measure is not refused
