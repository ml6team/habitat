Feature: Context v2, a typed artefact with sections that each have one writer
  A context holds instructions per module, a policy digest per department, a playbook of
  itemised entries, exemplars and tool guides beside note 020's lessons. Every new section is
  omitted when empty, so every recorded context keeps its id. Pure. Design note 107 §1, §8.

  Scenario: B107.1 Two playbook items with one id are refused
    Given a context whose playbook holds two items with the id "p1"
    When it is loaded
    Then it is refused naming "playbook"

  Scenario: B107.1 A playbook item that cites no episode is refused
    Given a context whose playbook item "p1" cites no episode
    When it is loaded
    Then it is refused naming "episodes"

  Scenario: B107.1 A digest rule that cites no clause is refused
    Given a context whose retail digest has a rule "R1" citing no clause
    When it is loaded
    Then it is refused naming "clauses"

  Scenario: B107.1 A malformed item id is refused
    Given a context whose playbook item has the id "item-1"
    When it is loaded
    Then it is refused naming "id"

  Scenario: B107.1 An exemplar of more than 8 steps is refused
    Given a context whose exemplar has 9 steps
    When it is loaded
    Then it is refused naming "steps"

  Scenario: B107.1 A playbook over 40 items is refused
    Given a context whose playbook holds 41 items
    When it is loaded
    Then it is refused naming "playbook"

  Scenario: B107.8 A context recorded before v2 keeps its id
    Given the context recorded with lessons before v2
    When its id is computed now
    Then it equals the id it was recorded with

  Scenario: B107.9 The same content has one id and any section changes it
    Given a context with instructions, a digest, a playbook, exemplars and tool guides
    When its id is computed twice
    Then the ids are equal
    And changing any one section changes the id

  Scenario: B107.9 Empty v2 sections are omitted from the content
    Given a context with instructions for "triage" and "resolve" only
    When its content is serialised
    Then it holds no "digests", "playbook", "exemplars" or "tool_guides" key

  Scenario: B107.8 Planner and verifier instructions are optional modules
    Given an agent with the modules "triage" and "resolve"
    When a context with instructions for "triage", "resolve", "planner" and "verifier" is checked
    Then it fits the agent
    And a context with instructions for "triage", "resolve" and "plan" does not

  Scenario: B107.18 Each section's tokens are estimated at four characters a token
    Given a context whose resolve instructions are 400 characters and whose playbook item is 120
    When its section tokens are computed
    Then the instructions count 100 tokens and the playbook 30 or more
