Feature: Control asks for the customer's survey after the verdict
  After an episode is graded and completed, control asks the grader for the simulated
  customer's survey through the survey's own role, and records its answer, or why there is
  none, as the grader's. The grade is recorded first and never changes. A workspace without
  `constitution/survey.yaml` surveys nothing. Offline: fake services. Design note 175, part A
  (A3, A5, A6).

  Background:
    Given the reference workspace, whose survey asks through the role "customer.survey"

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B175.8 A workspace without a survey asks for none
    Given the workspace has no survey file
    When an episode is played
    Then the grader is never asked for a survey
    And the run records no survey

  Scenario: B175.8 A survey file that cannot be read is refused at validation, naming the file
    Given the survey file names the role "judge.survey"
    When the survey is checked
    Then the check fails naming "survey.yaml" and "not a customer.* model role"

  Scenario: B175.8 A visit whose customer was not simulated is not surveyed
    Given the next record's customer is a replay
    When an episode is played
    Then the grader is never asked for a survey

  Scenario: B175.3 A grader that does not answer fails the survey with why, and the grade stands
    Given the grader answers the survey with status 500
    When an episode is played
    Then the run records a failed survey because "the grader did not answer the survey (500)"
    And the episode's grade is recorded as the grader gave it

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B175.5 The grader is asked with the survey's own role, and its answer is recorded after the grade
    Given the grader answers the survey with CSAT 4 and recommend 8
    When an episode is played
    Then the grader is asked once, with an endpoint of role "customer.survey"
    And the run records CSAT 4 and recommend 8, by the grader, after the episode's grade and its completion

  Scenario: B175.8 A valid survey file passes its check
    When the survey is checked
    Then the check passes naming "customer.survey"
