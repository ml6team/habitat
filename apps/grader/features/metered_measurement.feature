Feature: The sealed measurement is metered inside the grader's zone
  Sealed calls never reach control's usage stream. The grader tags a sealed request's model
  calls with the request's meter tag beside the sealed mark, sums its trace store's model
  spans that carry the tag, per role and retries included, and returns that aggregate with
  the evidence, with no task, episode or session identifier. The trace store is written by
  the test, and the episodes are fakes: no model is called. Design note 103.

  Scenario: B103.13 The measurement's aggregate holds no identifier of a task, an episode or a session
    Given a sealed measurement request tagged "run-a/measure/-"
    When the grader returns its evidence
    Then the evidence's metered usage is a list of per-role sums
    And it holds no task id, episode id or session id

  Scenario: B103.13 The aggregate sums every tagged sealed call, retries included
    Given a sealed measurement request tagged "run-a/measure/-" whose episodes made 40 model calls, 3 of them retried after throttling
    And the trace store holds those spans and 10 spans of another request
    When the grader returns its evidence
    Then the metered usage counts the request's 43 calls and none of the other request's

  Scenario: B103.13 Every endpoint of a sealed request carries the request's tag and the sealed mark
    Given a sealed measurement request tagged "run-a/measure/-"
    When the grader builds the endpoints of its episodes
    Then every agent and customer endpoint sends the tag "run-a/measure/-" and the sealed mark
