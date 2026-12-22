Feature: An export becomes cases, steps, spans and outcomes
  The adapter reads an export in the shape of an observability platform's (observations
  sharing a trace id, each with its parent and type; scores) and returns the contract's rows.
  Design note 159 §2.

  Scenario: B159.37 A trace without a score is a case with no outcome
    Given an export with one trace of two agents and no score
    When the export is adapted
    Then its case has no outcome
    And no outcome is returned

  Scenario: B159.37 Traces become cases, agents steps, observations spans and scores outcomes
    Given an export with one trace of two agents, a model call and a tool call each, and a person's score of the trace
    When the export is adapted
    Then there is one case with the trace's id and its process
    And there are two steps, one for each agent, in order, each in its department
    And every observation is a span with its parent, its kind and its step
    And the model call's span has its tokens and its content
    And the score is an outcome of the case given by a person
    And the case's outcome is "right"

  Scenario: B159.37 A hand-over is inferred and marked so
    Given an export with one trace of two agents and no score
    When the export is adapted
    Then one hand-over span joins the first agent to the second
    And the hand-over is marked inferred

  Scenario: B159.37 An export's cases are assigned to partitions once, by a seed
    Given 40 case ids and the seed 7
    When the cases are assigned with half held out
    Then every case is in learning or held out and both partitions hold cases
    And assigning again gives the same partitions
