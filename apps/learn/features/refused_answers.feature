Feature: An answer the record refuses is returned to the agent once
  An agent's SUBMIT is checked against the record's own rules before the run ends. A diagnosis
  with a field the record does not hold was refused after the run, and the whole move was
  lost for it: in experiment 5 one diagnose move returned three diagnoses, each with two
  fields nobody asked for, and recorded none. The first SUBMIT the record would refuse now
  comes back to the agent's code as the step's error, with the record's words; what the
  agent submits next is its answer. The models are scripted: no model and no network is
  called. Design note 159, "An answer the record refuses is returned to the agent once".

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B159.127 A second answer the record refuses is not returned again
    Given a diagnostic agent that submits a diagnosis with the unknown field "covers_note" every time
    When the diagnosis is run
    Then the main model was asked 2 times
    And the result holds no diagnosis
    And the result's refused item 1 says "covers_note: Extra inputs are not permitted"

  Scenario: B159.128 An answer the record takes is not returned
    Given a diagnostic agent that submits a diagnosis the record takes
    When the diagnosis is run
    Then the main model was asked 1 time
    And the result holds 1 diagnosis and nothing refused

  Scenario: B159.126 Nothing of a returned answer is recorded
    Given a diagnostic agent that submits a diagnosis with the unknown field "covers_note" and then without it
    When the diagnosis is run
    Then the result holds 1 diagnosis and nothing refused

  # --- What happens ---------------------------------------------------------------------------

  Scenario: B159.126 A diagnosis with an unknown field is returned with the record's words
    Given a diagnostic agent that submits a diagnosis with the unknown field "covers_note" and then without it
    When the diagnosis is run
    Then the main model was asked 2 times
    And ask 2 of the main model holds "The record refuses this answer"
    And ask 2 of the main model holds "item 1: covers_note: Extra inputs are not permitted"
    And ask 2 of the main model holds "SUBMIT the whole answer again"

  Scenario: B159.126 The agent's variables are still there when its answer is returned
    Given a diagnostic agent that keeps its diagnosis in a variable, submits it with an unknown field and then removes the field
    When the diagnosis is run
    Then the result holds 1 diagnosis and nothing refused

  Scenario: B159.129 A returned answer names every refused item and says the others stand
    Given a diagnostic agent that submits one diagnosis the record takes and one with no cases, and then both corrected
    When the diagnosis is run
    Then ask 2 of the main model holds "item 2: cases: a diagnosis names at least one case it read"
    And ask 2 of the main model does not hold "item 1:"
    And the result holds 2 diagnoses and nothing refused

  Scenario: B159.130 A plan the record refuses is returned once
    Given a performance agent that submits a plan that predicts nothing and then a whole plan
    When the plan is asked for
    Then the main model was asked 2 times
    And ask 2 of the main model holds "The record refuses this answer"
    And the answer holds the plan and no error

  Scenario: B159.131 A change set refused at its checks is returned once
    Given a performance agent that submits a change set for a module the agent does not have and then one for "resolve"
    When the change set is asked for
    Then the main model was asked 2 times
    And ask 2 of the main model holds "The record refuses this answer"
    And the answer holds 1 change and no error
