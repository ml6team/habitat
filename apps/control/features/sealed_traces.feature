Feature: Model calls outside a sealed run carry no sealed mark
  Only the grader marks a run's model calls as sealed; an open episode run by control sends
  its calls unmarked, and its request to the rollout unmarked, so its spans, tool calls
  included, reach the advisory platforms. Design notes 067 and 095.

  Scenario: B067.1 An open episode's model endpoints carry no sealed header
    Given the reference workspace with fake services
    When "ava" runs an open episode on retail task "1"
    Then no model endpoint the rollout received carries the sealed header

  Scenario: B095.3 An open episode's request to the rollout is not marked sealed
    Given the reference workspace with fake services
    When "ava" runs an open episode on retail task "1"
    Then no episode request the rollout received is marked sealed
