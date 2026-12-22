Feature: Owned model training is gone, and what it recorded still reads
  Owned model training (notes 045 to 047) is deleted until it can be tested. A manifest that
  asks for an owned model is refused, nothing in the repository trains, serves, routes, gates
  or shows one, and a run log that recorded owned-model events still loads. The agent's own
  triage module (note 044) and the lab's model options (note 099) stay. Design note 121.

  Scenario: B121.9 A manifest that sets owned_model is refused
    Given an agent manifest with "owned_model: true"
    When the workspace is validated
    Then it is refused naming the removed field "owned_model"

  Scenario: B121.9 Nothing trains, serves, routes, gates or shows an owned model
    When the repository is read
    Then there is no trainer app, model round, model route, model gate or owned-model view
    And "make help" lists none of train, serve-owned and gate-model
    And scripts/check.py names no native-only project

  Scenario: B121.10 A run log with owned-model events still loads
    Given a run log recorded with a model-layer proposal, a model-layer promotion and a triage decision
    When the log is read and its registry folded
    Then it loads and the events stay in its history
    And the active context and harness are those the log's other events set

  Scenario: B121.10 A held decision on the model layer in an old log waits for no one
    Given a run log recorded with a model-layer gate decision held for a person
    When its decisions that wait for a person are listed, and a person approves it
    Then none waits, and the approval is refused naming note 121
