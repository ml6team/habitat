Feature: Rubric judges score an episode or say why they could not
  A judge reads a rubric people own and an episode as a reviewer reads it, never the
  grader's verdict. Its answer becomes a score in [0, 1] with feedback, or no score with
  the reason: a judge's score is never made up. Design note 079.

  Scenario Outline: B079.1 An answer that is not a score fails closed
    Given the completion rubric
    When the judge answers <answer>
    Then there is no score
    And the reason mentions "<reason>"

    Examples:
      | answer                                           | reason             |
      | "The agent did well."                            | no JSON object     |
      | '{"feedback": "fine"}'                           | no numeric score   |
      | '{"score": "0.8", "feedback": "fine"}'           | no numeric score   |
      | '{"score": true, "feedback": "fine"}'            | no numeric score   |
      | '{"score": 1.4, "feedback": "too high"}'         | outside [0, 1]     |
      | '{"score": -0.1, "feedback": "too low"}'         | outside [0, 1]     |
      | '{"score": NaN, "feedback": "not a number"}'     | not finite         |

  Scenario: B079.1 An unscored verdict records no event
    Given the completion rubric
    When the judge answers "I cannot tell."
    Then no EvaluationScored is built for the episode

  Scenario: B079.1 A scored verdict in a code fence is read
    Given the completion rubric
    When the judge answers a fenced '{"score": 0.75, "feedback": "Refund issued, customer told."}'
    Then the score is 0.75
    And the feedback is "Refund issued, customer told."
    And an EvaluationScored is built with the rubric's digest, the judge's role and the host

  Scenario: B079.3 The judge reads the policy and the conversation, never the grade
    Given an episode whose grader verdict is "fail" with a failed check "DB" and a state diff
    When the judge's view is built with the policy "Refunds go to the original payment method."
    Then the view holds the policy, the customer's messages, the agent's replies and its tool calls
    And the view holds no verdict, check name, gold digest or state diff

  Scenario: B079.3 Long tool results are clipped in the view
    Given an episode with a tool result of 5000 characters
    When the judge's view is built with the policy "Be kind."
    Then the tool result in the view is at most 1000 characters and says it was clipped

  Scenario: B079.4 An episode no scripted answer matches is unscored
    Given scripted answers for the completion rubric on department "retail" task "3" only
    When an episode of "airline" task "7" is judged by the scripted judges
    Then there is no score
    And the reason mentions "no scripted answer"

  Scenario: B079.4 A scripted answer goes through the same parser
    Given scripted answers for the completion rubric on department "retail" whose answer is "not json"
    When an episode of "retail" task "3" is judged by the scripted judges
    Then there is no score
    And the reason mentions "no JSON object"

  Scenario: B079.4 The first matching scripted answer wins
    Given scripted answers where a "retail" entry containing "refund" scores 1 and a later "retail" entry scores 0
    When an episode of "retail" task "3" whose conversation mentions a refund is judged by the scripted judges
    Then the score is 1.0

  Scenario: B079.9 A rubric's digest follows its content and the prompt version
    Given the completion rubric
    Then its digest is the same when computed twice
    And its digest changes when a criterion changes
    And its digest changes when the threshold changes

  Scenario: B079.10 A parsed score is the answer's own number
    Then for any number in the answer, a parsed score equals it and lies in [0, 1]

  Scenario: B079.11 An arm's completion and quality are means over its scored runs
    Given validation gating runs for the candidate scored 1.0, 0.5 and unscored on completion
    And validation gating runs for the incumbent with no completion score
    When the validation evidence is summarised
    Then the candidate's completion is 0.75
    And the incumbent's completion is unset

  Scenario: B079.11 A judge request carries the rubric's criteria and the view
    Given the completion rubric
    And an episode whose grader verdict is "pass" with a failed check "DB" and a state diff
    When the judge request is built
    Then the system message names every criterion and the answer format
    And the user message is the episode's view
