Feature: The information rule decides each layer's fields
  Content is context, the mechanism inside one agent's loop is harness, what the organisation
  provides is environment (ADR information-rule). Tool notes are context: no harness candidate changes
  them. The context round searches every module that runs, and every section a learner may
  write. Pure. Design note 107 §2, §7.

  Scenario: B107.4 A harness candidate that changes tool notes is refused
    Given a workspace envelope whose harness may change "tool_notes"
    And an incumbent profile without tool notes
    When a harness candidate adds a note for "get_order" and is checked
    Then it is refused saying tool notes are context

  Scenario: B107.4 A profile's tool notes still load with their id
    Given a profile recorded with a tool note for "get_order"
    When it is loaded now
    Then its id is unchanged

  Scenario: B107.4 The selection settings are omitted at their defaults
    Given a harness profile with the default settings
    When its content is serialised
    Then it holds no "playbook_k" or "exemplar_k" key
    And a profile with playbook_k 1 holds it

  Scenario: B107.15 A round's components are every module that runs, then the sections
    Given an agent with the modules "triage" and "resolve" in a department with processes
    And a profile that turns on the planner
    When the context round's components are computed
    Then they are "playbook", "exemplars", "resolve", "tool_guides", "triage" and "planner" in that order

  Scenario: B107.15 Triage is not searched where no department has processes
    Given an agent with the modules "triage" and "resolve" in a department without processes
    And a profile with no sub-agents
    When the context round's components are computed
    Then they are "playbook", "exemplars", "resolve" and "tool_guides" in that order

  Scenario: B107.15 A parent without an optional module gets the harness's default
    Given a context with instructions for "triage" and "resolve"
    And the harness's default for "planner" is "Plan the calls."
    When its instructions are filled for the components "resolve" and "planner"
    Then the planner's instructions are "Plan the calls."
