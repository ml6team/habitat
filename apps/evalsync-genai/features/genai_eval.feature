Feature: The Gen AI evaluation service adapter, as an interface
  A rubric and an episode's view become an evaluateInstances request with the same prompt
  Langfuse's evaluator uses and an explicit judge model; a result becomes a score or fails
  closed. No transport exists until the Google Cloud project does. Design note 080.

  Scenario: B080.4 A request without an explicit judge model is refused
    Given the completion rubric and an episode's view
    When a request is built without a judge model
    Then it is refused naming the judge model

  Scenario: B080.8 The request carries the shared prompt, the view and the explicit model
    Given the completion rubric and an episode's view
    When a request is built for model "gemini-3.5-flash" in project "lab" at location "eu"
    Then its metric prompt template is Habitat's judge prompt for the rubric
    And its JSON instance holds the episode's view
    And its autorater model is "projects/lab/locations/eu/publishers/google/models/gemini-3.5-flash"

  Scenario Outline: B080.8 A result becomes a score or fails closed
    Given the completion rubric and an episode's view
    When the service answers <result>
    Then the verdict is <verdict>

    Examples:
      | result                                                                      | verdict                       |
      | '{"pointwiseMetricResult": {"score": 0.8, "explanation": "Done."}}'         | score 0.8 with feedback Done. |
      | '{"pointwiseMetricResult": {"score": 4, "explanation": "Good."}}'           | unscored: outside [0, 1]      |
      | '{"pointwiseMetricResult": {"explanation": "No score."}}'                   | unscored: no numeric score    |
      | '{"error": {"code": 403}}'                                                  | unscored: no metric result    |

  Scenario: B080.9 Without a transport every episode is unscored with the reason
    Given the completion rubric and an episode's view
    When the adapter judges without a transport
    Then the episode is unscored with a reason mentioning "Google Cloud project"
