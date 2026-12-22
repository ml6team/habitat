Feature: The environment search reports what its designer used
  The designer calls its model through EnvHarness's client; the search counts every answered
  call's usage report (prompt tokens with their cached part, and completion tokens) under the
  designer's role and puts the sum on its result. The designer's model here is scripted and
  answers offline: no model is called. Design note 100.

  Scenario: B100.4 A search that never called the designer reports no usage
    Given a designer model on "design.envsearch" that reports different tokens on every call
    When the bandit arm searches alone with a budget of 4 rollouts
    Then the designer answered no call
    And the result holds no usage

  Scenario: B100.4 A search names the designer's role with the sum of its calls
    Given a designer model on "design.envsearch" that reports different tokens on every call
    When the designer arm searches with it, with a budget of 8 rollouts and 3 designer calls
    Then the designer answered more than one call
    And the result's usage is one entry on "design.envsearch" summing every call's input, cached input and output tokens
