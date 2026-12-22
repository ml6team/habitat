Feature: A judge's agreement with people's reviews, real and simulated apart
  A judge's score at or above its rubric's threshold says done; a person's review says ok,
  rework or that the grade is wrong. Agreement is counted over episodes with both, from
  real people's reviews for the gate, with simulated people's reported apart. Design
  note 081.

  Scenario: B081.1 Simulated reviews alone give no real label
    Given completion scores 0.9 on "e1" and 0.2 on "e2"
    And a simulated person reviewed "e1" as "ok" and "e2" as "rework"
    When the completion judge's calibration is computed
    Then it has 0 labels and no agreement
    And the report gives simulated people 2 labels at agreement 1.0

  Scenario: B081.2 The floor needs 50 real labels at 80% agreement
    Given 49 episodes a real person reviewed, on all of which the judge agrees
    When the calibration report is built
    Then the completion row says the floor is not met

  Scenario: B081.2 Agreement below 80% on enough labels does not meet the floor
    Given 50 episodes a real person reviewed, on 39 of which the judge agrees
    When the calibration report is built
    Then the completion row has agreement 0.78
    And the completion row says the floor is not met

  Scenario: B081.2 Agreement of 80% on 50 labels meets the floor
    Given 50 episodes a real person reviewed, on 40 of which the judge agrees
    When the calibration report is built
    Then the completion row says the floor is met

  Scenario Outline: B081.3 A review that the grade is wrong
    Given a <outcome> episode "e1" with <rubric> score <score>
    And a real person reviewed "e1" as "grade_wrong"
    When the <rubric> judge's calibration is computed
    Then it has <labels> labels and agreement <agreement>

    Examples:
      | outcome     | rubric     | score | labels | agreement |
      | failed      | completion | 0.9   | 1      | 1.0       |
      | passed      | completion | 0.9   | 1      | 0.0       |
      | ungradable  | completion | 0.9   | 0      | none      |
      | failed      | quality    | 0.9   | 0      | none      |

  Scenario: B081.4 A person's latest review of an episode counts, once
    Given completion scores 0.9 on "e1"
    And a real person reviewed "e1" as "rework" and later as "ok"
    When the completion judge's calibration is computed
    Then it has 1 labels and agreement 1.0

  Scenario: B081.5 Agreement compares the judge's verdict with the person's label
    Given completion scores 0.9 on "e1", 0.1 on "e2" and 0.6 on "e3"
    And a real person reviewed "e1" as "ok", "e2" as "ok" and "e3" as "rework"
    When the completion judge's calibration is computed
    Then it has 3 labels and agreement 0.3333

  Scenario: B081.5 Agreement is a share and is perfect when the judge matches the people
    Then for any scores and reviews, agreement lies in [0, 1] and is 1 when every judge verdict equals the person's label

  Scenario: B081.6 The simulated person's own agreement with real people
    Given episodes "e1", "e2" and "e3" reviewed by a real person as "ok", "rework" and "ok"
    And the same episodes reviewed by a simulated person as "ok", "ok" and "ok"
    When the calibration report is built
    Then the simulated person agrees with real people on 2 of 3 episodes
