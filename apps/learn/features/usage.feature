Feature: A round reports what its learner's models used
  The learn app counts every call of every language model it builds, from the history DSPy
  keeps of each call (prompt tokens with their cached part, and completion tokens), under the
  endpoint's role, and puts the sum per role on the round's result. Every model here is a
  stand-in that answers offline with the usage it is scripted to report: no model is called.
  Design note 100.

  Scenario: B100.3 A context round sums every reflection call on its role
    Given a reflection model on "reflect.gepa" that reports different tokens on every call
    When a context round runs with a budget of 20
    Then the model answered more than one call
    And the result's usage is one entry on "reflect.gepa" summing every call's input, cached input and output tokens

  Scenario: B100.3 A harness round sums every reflection call on its role
    Given a reflection model on "reflect.harness" that reports different tokens on every call
    When a harness round runs with a budget of 20
    Then the model answered more than one call
    And the result's usage is one entry on "reflect.harness" summing every call's input, cached input and output tokens
