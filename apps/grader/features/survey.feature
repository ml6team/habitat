Feature: The grader asks the customer's survey after the verdict
  `POST /survey` asks the simulated customer the workspace's survey about one graded visit,
  through the survey's own role at temperature 0 (or a repeat's temperature, A10), and replies with the scores and reasons or
  why there are none. `/grade` is untouched: no verdict can be moved by a survey. Design note
  175, part A (A3 to A6).

  Background:
    Given the desk workspace with the survey of the commerce demo
    And a graded open visit on task "v1" whose transcript holds an agent tool call

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B175.5 An endpoint of another role is never called
    When the visit is surveyed with an endpoint of role "customer.desk"
    Then no model is called
    And the survey failed because "the endpoint's role customer.desk is not the survey's role customer.survey"

  Scenario: B175.3 An answer that cannot be read fails the survey and leaves the grade as it was
    Given the model answers "Five stars, thanks!"
    When the visit is surveyed with an endpoint of role "customer.survey"
    Then the survey failed because "the answer holds no JSON object"
    And the visit grades as it did before the survey

  Scenario: B175.3 A model that does not answer fails the survey with why
    Given the model's route fails with "connection refused"
    When the visit is surveyed with an endpoint of role "customer.survey"
    Then the survey failed because "the model did not answer: connection refused"

  Scenario: B175.4 The model is sent no agent tool call, no verdict and no gold
    Given the model answers {"csat": 4, "csat_reason": "Done.", "recommend": 7, "recommend_reason": "Fine."}
    When the visit is surveyed with an endpoint of role "customer.survey"
    Then the model's input holds no agent tool call, no tool result of the agent's, no verdict and no gold

  Scenario: B175.8 A workspace without a survey surveys nothing
    Given the workspace has no survey file
    When the visit is surveyed with an endpoint of role "customer.survey"
    Then the grader answers 404 naming "survey.yaml"
    And no model is called

  Scenario: B175.8 A sealed task is never surveyed
    When a visit on sealed task "s1" is surveyed with an endpoint of role "customer.survey"
    Then the grader answers 403
    And no model is called

  Scenario: B175.9 A request's temperature outside 0 to 2 is refused before any model is called
    Given the model answers {"csat": 4, "csat_reason": "Done.", "recommend": 7, "recommend_reason": "Fine."}
    When the visit is surveyed with an endpoint of role "customer.survey" and a request temperature of 2.5
    Then the grader refuses the request as invalid
    And no model is called

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B175.7 An answer in range is returned with the model, temperature 0 and both digests
    Given the model answers {"csat": 4, "csat_reason": "Fixed after one retry.", "recommend": 8, "recommend_reason": "Quick."}
    When the visit is surveyed with an endpoint of role "customer.survey" at temperature 0.7
    Then the survey reads CSAT 4 and recommend 8 with both reasons
    And the model was called once, at temperature 0
    And the reply names the model, temperature 0, the survey's digest and the prompt's digest

  Scenario: B175.9 A request's temperature is the one asked at, and the reply records it
    Given the model answers {"csat": 3, "csat_reason": "Slow.", "recommend": 6, "recommend_reason": "Fine."}
    When the visit is surveyed with an endpoint of role "customer.survey" and a request temperature of 0.7
    Then the model was called once, at temperature 0.7
    And the reply names temperature 0.7
