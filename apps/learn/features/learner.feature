Feature: The context learner proposes from train evidence only
  GEPA reflects on train episodes only. The lessons writer and its merge rules were removed
  by note 121. Design notes 023 and 121.

  Scenario: B023.11 The reflective dataset holds train episodes only
    Given evaluated episodes on train task "1" and validation task "5"
    When the reflective dataset is built for "resolve"
    Then it holds one record, for task "1"
    And the record's feedback names the outcome, the failed checks and the first difference from gold
