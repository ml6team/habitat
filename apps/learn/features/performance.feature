Feature: The performance agent writes a plan and a change set at its workshop
  Control asks the performance agent twice in a loop: for a plan that answers one diagnosis,
  and for the change set that carries the plan out. Each is a recursive language model with
  the reading servers' tools and the workshop's: functions of the learn service over the
  bench control sent with the ask, given here in the process as for an ask with no `workshop`
  server (the server's way in is `workshop_server.feature`, design note 160). A change set is written in a shape a model can write
  and returned in the shape a learner's attempt returns, one change a surface, so control
  registers it as it registers an attempt. It is checked where it is written and refused with
  reasons. The models are scripted and the servers in-process. Design note 159, "How step 3
  is built"; a change set with no plan, started from an earlier one: "How steps 4 and 5 are
  built".

  Scenario Outline: B159.54 A change set that cannot be played is refused with the reason
    Given a bench for the agent "ava" with a context and a harness layer
    And the learning cases' specifics "W2378156"
    When the change set <change set> is checked
    Then it has the problem "<problem>"
    And it holds no change

    Examples:
      | change set                         | problem                                           |
      | that is a text                     | a change set is a list of changes                 |
      | that is empty                      | a change set holds at least one change            |
      | on the surface "curriculum"        | no surface 'curriculum'                           |
      | whose instructions are the current | the instructions are unchanged                    |
      | that sets max_steps to 90          | outside the envelope                              |
      | that sets an unknown setting       | no setting 'temperature'                          |
      | that sets the plugins              | a plugin is not a setting                         |
      | with a playbook item of 301 chars  | a playbook item is at most 300 characters         |
      | that replaces the item "p9"        | replace p9: unknown id                            |
      | that names the order "W2378156"    | carries its learning tasks' specifics: W2378156   |
      | with two changes to the playbook   | two changes on the surface 'playbook'             |
      | with a playbook operation "merge"  | an operation is one of add, replace, remove       |

  Scenario: B159.54 A module the agent does not run cannot be rewritten
    Given a bench for the agent "ava" that runs the module "resolve" alone
    When the change set that rewrites the module "triage" is checked
    Then it has the problem "the agent runs no module 'triage'"

  Scenario: B159.54 A layer the bench does not hold cannot be changed
    Given a bench for the agent "ava" with a context layer only
    When the change set that sets max_steps to 20 is checked
    Then it has the problem "the harness layer is not offered in this run"

  Scenario: B159.65 A change set on three surfaces becomes one learner-shaped change a surface, with its lines
    Given a bench for the agent "ava" with a context and a harness layer
    When a change set that rewrites resolve, adds a playbook item and sets max_steps to 20 is checked
    Then it has no problem
    And its changes are on the surfaces "resolve, playbook, settings" in that order
    And the resolve change holds the module's new instructions and their diff as lines
    And the playbook change holds the item as "p1" for the agent's department, citing the bench's learning episodes
    And the settings change holds the complete settings with max_steps 20 and the line "max_steps: 40 -> 20"

  Scenario: B159.64 A plan that names no change is refused and the answer holds an error
    Given a plan ask for the diagnosis "refunds issued without a lookup"
    And a performance agent scripted to submit a plan with no change
    When the performance agent is asked for a plan
    Then the plan answer's error says "a plan names at least one change"
    And the plan answer holds no plan

  Scenario: B159.64 A plan may answer that the diagnosis is not supported, with its evidence
    Given a plan ask for the diagnosis "refunds issued without a lookup"
    And a performance agent scripted to submit "not supported" with evidence
    When the performance agent is asked for a plan
    Then the plan is not supported and holds its evidence
    And the plan answers the ask's diagnosis record

  Scenario: B159.64 The agent is given the diagnosis, its counts, the learning cases and the earlier results, and returns a plan
    Given a plan ask for the diagnosis "refunds issued without a lookup"
    And an MCP server "memory" whose address names the tool "read"
    And a performance agent scripted to read the configuration and submit a plan of two changes
    When the performance agent is asked for a plan
    Then the plan holds 2 changes, what it predicts, what it puts at risk and a trial of 3 tasks
    And the plan answers the ask's diagnosis record
    And the agent was given the class in words, its query, its cause, its lever and what refutes it
    And the agent was given the counts "selects 12 learning cases (3 passed) and 9 held-out cases (2 passed)"
    And the agent was given the learning cases and the earlier results
    And the agent's tools include "workshop_configuration" and "memory_read" and not "memory_remember"
    And the workshop's configuration was read from the interpreter
    And the plan answer reports its iterations and its usage

  Scenario: B159.64 The agent is told to change a task type or a process, and to contrast passed with failed cases
    Given the performance agent's instructions and its contracts
    Then they say to write a change at the level of a task type or a process, not one turn of one case
    And they say to contrast passed with failed cases
    And they say a procedure for a whole task type carried where a rule for one decision did not

  Scenario: B159.54 A change set that fails its checks when submitted is returned as an error with no change
    Given an implement ask for the diagnosis "refunds issued without a lookup"
    And the learning cases' specifics "W2378156"
    And a performance agent scripted to submit instructions that name the order "W2378156"
    When the performance agent is asked for a change set
    Then the implement answer's error says "carries its learning tasks' specifics: W2378156"
    And the implement answer holds no change

  Scenario: B159.54 Asked once more, the agent is told why its change set was refused
    Given an implement ask for the diagnosis "refunds issued without a lookup"
    And control refused the agent's previous change set because "carries its learning tasks' specifics: DFW"
    And a performance agent scripted to check and submit a change set on two surfaces
    When the performance agent is asked for a change set
    Then the agent's contract says its previous change set was refused because "carries its learning tasks' specifics: DFW"

  Scenario: B159.65 The agent checks its change set at the workshop and submits it on two surfaces
    Given an implement ask for the diagnosis "refunds issued without a lookup"
    And a performance agent scripted to check and submit a change set on two surfaces
    When the performance agent is asked for a change set
    Then the implement answer has no error
    And the implement answer's changes are on the surfaces "resolve, settings" in that order
    And each change holds its lines and names no refusal
    And the implement answer's summary is the agent's own
    And the workshop's check answered the agent with no problem

  Scenario: B159.93 An ask with no plan and no earlier change set to start from is an error before any model is called
    Given an implement ask for the diagnosis "refunds issued without a lookup"
    And the ask holds no plan
    When the performance agent is asked for a change set
    Then the implement answer's error is "the ask holds no plan and no earlier change set to start from: a change set carries out a plan, or starts from an adopted change set of the precedents"
    And the implement answer holds no change
    And no model was built

  Scenario: B159.93 With no plan the agent starts from an earlier adopted change set's lines
    Given an implement ask for the diagnosis "refunds issued without a lookup"
    And the ask holds no plan
    And the ask holds the lines of an earlier adopted change set
    And a performance agent scripted to check and submit a change set on two surfaces
    When the performance agent is asked for a change set
    Then the implement answer has no error
    And the implement answer's changes are on the surfaces "resolve, settings" in that order
    And the agent was given the earlier change set's lines and the diagnosis, and no plan
    And its instructions say no plan was written and to start from the earlier change set
    And the agent's contract is the change set's contract

  Scenario: B159.93 With a plan the agent is asked as before, whatever the ask holds to start from
    Given an implement ask for the diagnosis "refunds issued without a lookup"
    And the ask holds the lines of an earlier adopted change set
    And a performance agent scripted to check and submit a change set on two surfaces
    When the performance agent is asked for a change set
    Then the agent was given the plan and nothing of the earlier change set
    And its instructions are the change set's own

  Scenario: B159.66 The workshop's configuration is the agent's, read from the bench
    Given a bench for the agent "ava" with a context and a harness layer
    When the workshop's configuration is read
    Then it holds the instructions by module, the playbook items with id, type, scope and text
    And it holds the harness settings with the envelope's bounds
    And it holds the plugins, the model in words, the department's policy and its tools' names and descriptions

  Scenario: B159.66 The instructions learner proposes a change in the change set's shape
    Given an implement ask for the diagnosis "refunds issued without a lookup"
    And a context learner scripted to analyse the learning visits and rewrite the resolve instructions
    And a performance agent scripted to ask the instructions learner and submit what it proposed
    When the performance agent is asked for a change set
    Then the learner was asked with the agent's aim as its focus and its hypothesis
    And the implement answer's changes are on the surfaces "resolve" in that order
    And the resolve change holds the learner's instructions

  Scenario: B159.66 The harness learner proposes settings in the change set's shape
    Given an implement ask for the diagnosis "refunds issued without a lookup"
    And a harness learner scripted to analyse the learning visits and add the verifier
    And a performance agent scripted to ask the harness learner and submit what it proposed
    When the performance agent is asked for a change set
    Then the learner was asked for the settings surface alone
    And the implement answer's changes are on the surfaces "settings" in that order
    And the settings change adds the verifier

  Scenario: B159.66 A layer the bench does not hold, and the tools of later steps, answer that they are not offered
    Given a bench for the agent "ava" with a context layer only
    When the workshop's tools are asked
    Then "workshop_tune_harness" answers "not offered in this run"
    And "workshop_write_plugin" answers "not offered in this run"
    And "workshop_search_environment" answers "not offered in this run"
    And "workshop_screen" answers "not offered in this run"

  Scenario: B159.42 The learners' model calls count under the performance agent's token cap
    Given an implement ask for the diagnosis "refunds issued without a lookup"
    And a token cap of 300 tokens on the performance agent
    And a context learner scripted to analyse the learning visits and rewrite the resolve instructions
    And a performance agent scripted to ask the instructions learner and submit what it proposed
    When the performance agent is asked for a change set
    Then the implement answer's error is "token cap of 300 reached after 1 iterations"
    And the implement answer holds no change
    And the implement answer's usage counts the learner's calls

  Scenario: B159.58 Every model the performance agent calls is one the ask names
    Given an implement ask for the diagnosis "refunds issued without a lookup"
    And a context learner scripted to analyse the learning visits and rewrite the resolve instructions
    And a performance agent scripted to ask the instructions learner and submit what it proposed
    When the performance agent is asked for a change set
    Then every model built was built for an endpoint the ask holds
    And no module of the agents constructs an endpoint

  Scenario: B159.56 Nothing the performance agent is sent holds more of the held-out partition than the class's counts
    Given an implement ask for the diagnosis "refunds issued without a lookup"
    Then the inputs of the plan and of the change set are built from the ask alone
    And the only words of the held-out partition in them are the counts'
    And no ask of an agent has a field for a held-out task, a held-out case or a count per held-out task

  Scenario: B159.64 The service answers a plan ask and a change set ask as control posts them
    Given an implement ask for the diagnosis "refunds issued without a lookup"
    When control's body with the two models and the caps is posted to "/plan" and "/implement"
    Then each answer is 200 and is what the agent's run returned
