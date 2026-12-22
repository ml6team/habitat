Feature: The factorial: candidates composed, effects and Shapley values from cell means
  Frozen candidates of k layers are composed into 2^k configurations with the baseline; main
  effects, interactions and exact Shapley values come from the cells' success rates. Pure.
  Design note 105.

  Scenario: B105.12 Two candidates that change the same field cannot compose
    Given a context candidate and a harness candidate that both change the context
    When the factorial is built
    Then it is refused naming the field "context"

  Scenario: B105.12 Two layers give four cells
    Given a model candidate choosing "lite-low" for resolve and a context candidate with new instructions
    When the factorial is built
    Then it has 4 cells: the baseline, each candidate alone, and both together

  Scenario: B105.12 Effects and Shapley values from cell means
    Given cell success rates: baseline 0.50, model 0.60, context 0.55, both 0.70
    When the effects are estimated
    Then the model's main effect is 0.125 and the context's 0.075
    And the interaction is 0.025
    And the Shapley values are 0.125 for the model and 0.075 for the context, summing to 0.20
