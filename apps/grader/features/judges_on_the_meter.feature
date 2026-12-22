Feature: The judges' calls are inside the run's budget
  A judge's model call carries the tag of the episode it judges, so the run's meter counts
  it. A judge's call that meets a spent gateway budget is never retried: the episode's
  judging is incomplete, never a score, and the run stops. The judges' model is a stand-in
  that answers as scripted: no model is called. Design note 103.

  Scenario: B103.16 A judge's call carries the episode's tag
    Given a judging request for episode "ep1" whose judge endpoint control tagged "run-a/panel/ep1"
    When the grader judges the episode
    Then every judge call sent the tag "run-a/panel/ep1"

  Scenario: B103.16 A sealed episode's judge call carries the request's tag and the sealed mark
    Given a sealed measurement request tagged "run-a/measure/-" with judging on
    When the grader judges a sealed episode
    Then every judge call sent the tag "run-a/measure/-" and the sealed mark

  Scenario: B103.5 A judge's call that meets a spent budget is not retried and gives no score
    Given a judge whose model the gateway answers 429 with the budget marker
    When the grader judges an episode
    Then the call was made once
    And the episode's judging is incomplete with the cause "gateway_budget"
    And no score was given for that rubric

  Scenario: B103.5 A judge's 429 without the budget marker is throttling, as before
    Given a judge whose model the gateway answers 429 without the budget marker once, then answers
    When the grader judges an episode
    Then the judge's score is given

  Scenario: B130.9 A judge's model the gateway reports unavailable is asked again
    Given a judge whose model the gateway answers 503 once, then answers
    When the grader judges an episode
    Then the judge's score is given
