Feature: The grader marks every model call and tool call of a sealed run
  Every model endpoint the grader hands out for a sealed episode or sealed triage carries
  the sealed header, and every sealed episode it hands the rollout is marked sealed, so the
  rollout's tool calls carry the header too. The gateway records it on its spans and the
  collector keeps them out of every advisory platform. Design notes 067 and 095.

  Scenario: B067.1 A sealed gate's model calls carry the sealed header
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And a request whose resolve endpoint already sends the header "x-team: lab"
    And a customer simulator endpoint for "desk"
    When the grader runs the sealed evidence
    Then every resolve endpoint the rollout received carries the sealed header and "x-team: lab"
    And every customer endpoint the env runtime received carries the sealed header

  Scenario: B067.1 A sealed gate's arms with their own models carry the sealed header
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And arms with their own resolve endpoints
    When the grader runs the sealed evidence
    Then every resolve endpoint the rollout received carries the sealed header

  Scenario: B067.1 Sealed triage's model calls carry the sealed header
    Given a workspace whose pack declares processes
    And a customer simulator endpoint for "desk"
    When the grader runs sealed triage for both arms
    Then every triage endpoint the rollout received carries the sealed header
    And every customer endpoint the env runtime received carries the sealed header


  Scenario: B095.5 A sealed gate's episode requests are marked sealed, so their tool calls are
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    When the grader runs the sealed evidence
    Then every episode request the rollout received is marked sealed
