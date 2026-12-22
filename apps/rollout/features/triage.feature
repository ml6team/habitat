Feature: Triage names a process, alone or at the start of an episode
  The rollout sends the pure triage prompt to the triage role's model and parses one label;
  resolve receives the label and its description as its intent. Design note 044.

  Scenario: B044.9 Triage without processes is refused
    Given an opening in which the customer asks to cancel an order
    When triage is requested with no processes
    Then it is refused with status 422

  Scenario: B044.9 Triage alone answers a label, the raw answer and usage
    Given an opening in which the customer asks to cancel an order
    And a triage model that answers "cancel_order"
    When triage is requested with the processes "cancel_order", "inform" and "transfer"
    Then the reply's label is "cancel_order"
    And the reply carries the raw answer and the call's usage
    And the model was sent the triage prompt with every label

  Scenario: B044.8 An answer that names no process gives no label
    Given an opening in which the customer asks to cancel an order
    And a triage model that answers "I am not sure"
    When triage is requested with the processes "cancel_order", "inform" and "transfer"
    Then the reply has no label

  # Amended by B132.6: a write process's label reaches resolve as a suggestion.
  Scenario: B044.8 Resolve receives the label and its description as its intent
    Given an episode whose opening carries the processes "cancel_order", "inform" and "transfer"
    And a triage model that answers "cancel_order"
    When the episode runs
    Then resolve's intent is "The customer's first message suggests: cancel_order (Cancel a pending order)"
    And the summary's intent is "cancel_order"

  Scenario: B132.6 A transfer label never reaches resolve
    Given an episode whose opening carries the processes "cancel_order", "inform" and "transfer"
    And a triage model that answers "transfer"
    When the episode runs
    Then resolve's intent is empty
    And the summary's intent is "transfer"

  Scenario: B044.3 An episode without processes runs without triage
    Given an episode whose opening carries no processes
    And a triage model that answers "cancel_order"
    When the episode runs
    Then the triage model was not called
    And resolve's intent is empty
