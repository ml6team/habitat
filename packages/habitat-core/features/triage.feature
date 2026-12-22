Feature: Triage is a classification over a department's processes
  A pack declares its processes; triage names one label; the prompt is a pure function the
  rollout sends and the trainer trains on. Design note 044.

  Scenario: B044.4 A broken process catalogue names every problem
    Given a catalogue with the labels "cancel_order", "cancel_order" and "Return Items" and no "inform" or "transfer"
    When the catalogue is checked
    Then the problems name the duplicate "cancel_order"
    And the problems name the label "Return Items"
    And the problems name the missing "inform" and "transfer"

  Scenario: B044.4 A sound catalogue has no problems
    Given the retail catalogue "cancel_order", "return_items", "inform" and "transfer"
    When the catalogue is checked
    Then there are no problems

  Scenario: B044.12 The prompt names every label and hides the customer's tool results
    Given the retail catalogue "cancel_order", "return_items", "inform" and "transfer"
    And an opening where the customer checked their order on their side and asked to cancel it
    When the triage prompt is built twice
    Then both prompts are the same
    And the system message names every label once
    And no message contains the result of the customer's tool call

  Scenario Outline: B044.8 An answer names one label or none
    Given the retail catalogue "cancel_order", "return_items", "inform" and "transfer"
    When the model answers "<answer>"
    Then the parsed label is "<label>"

    Examples:
      | answer                                  | label        |
      | cancel_order                            | cancel_order |
      | `Return_Items`.                         | return_items |
      | <think>maybe inform</think>cancel_order | cancel_order |
      | The process is return_items.            | return_items |
      | cancel_order or return_items            |              |
      | refund                                  |              |
