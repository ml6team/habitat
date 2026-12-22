Feature: The diagnostic agent returns diagnoses from the record
  Given a scope and a question, the diagnostic agent runs as a recursive language model
  (`dspy.RLM`): its main model writes Python that an interpreter runs, the code calls the tools
  the agent was given and a second model for reading in bulk, and it submits diagnoses. Each
  diagnosis is checked before it is kept; one that fails a check is refused with its reason and
  the others stand. The models here are stand-ins scripted offline and the tools are plain
  functions or an in-process MCP server: no model and no network is called.
  Design note 159 §3 and §4.

  Scenario: B159.35 A diagnosis whose class query is not one SELECT returning case_id is refused, and the valid one beside it is kept
    Given an agent's answer with a valid diagnosis of "refunds issued without a lookup"
    And a diagnosis of "writes to the record" whose class query is "WITH gone AS (DELETE FROM cases RETURNING case_id) SELECT case_id FROM gone"
    And a diagnosis of "not a query" whose class query is "DELETE FROM cases"
    And a diagnosis of "no case column" whose class query is "SELECT run FROM cases"
    And a diagnosis of "names a schema" whose class query is "SELECT case_id FROM record.cases"
    When the answer is checked for the scope "department:billing"
    Then the diagnoses kept are "refunds issued without a lookup"
    And item 2 is refused because "a class query is one SELECT and writes nothing"
    And item 3 is refused because "a class query is one SELECT"
    And item 4 is refused because "a class query returns the column case_id"
    And item 5 is refused because "a class query names a schema"

  Scenario: B159.35 A diagnosis with an unknown lever or no case read is refused with its reason
    Given an agent's answer with a valid diagnosis of "refunds issued without a lookup"
    And a diagnosis of "a lever that does not exist" whose lever is "prompt"
    And a diagnosis of "nothing read" that names no case
    When the answer is checked for the scope "department:billing"
    Then the diagnoses kept are "refunds issued without a lookup"
    And item 2 is refused because "lever"
    And item 3 is refused because "cases"

  Scenario: B159.35 An answer that is not a list of diagnoses is refused whole
    Given an agent's answer that is the text "the work fails at refunds"
    When the answer is checked for the scope "department:billing"
    Then no diagnosis is kept
    And item 0 is refused because "not a list of diagnoses"

  Scenario: B159.42 An agent whose two models have used its token cap is refused its next model call
    Given a token cap of 250 tokens
    And a main model scripted to search the interactions, ask the second model, and submit one valid and one refused diagnosis
    And a second model that answers every call
    And a tool "interactions_search" given as a Python function
    When the diagnostic agent is asked "Where does billing fail?" for the scope "department:billing"
    Then the result's error is "token cap of 250 reached after 2 iterations"
    And the result holds no diagnosis
    And the main model answered 2 calls and the second model 1
    And the result reports 2 iterations, 1 call to the second model and a trajectory of 0 steps
    And the result's usage counts 330 tokens

  Scenario: B159.42 The cap counts both models, and a refused call to the second model is never sent
    Given a token cap of 200 tokens
    And a main model scripted to search the interactions, ask the second model, and submit one valid and one refused diagnosis
    And a second model that answers every call
    And a tool "interactions_search" given as a Python function
    When the diagnostic agent is asked "Where does billing fail?" for the scope "department:billing"
    Then the result's error is "token cap of 200 reached after 2 iterations"
    And the result holds no diagnosis
    And the main model answered 2 calls and the second model 0

  Scenario: B159.42 A token cap below one token is refused, and the cap is 2,000,000 tokens unless set
    Given caps that name no token cap
    Then the token cap is 2000000
    And a token cap of 0 is refused

  Scenario: B159.35 An agent that fails returns an error text and no diagnosis
    Given a main model that cannot be reached
    When the diagnostic agent is asked "Where does billing fail?" for the scope "department:billing"
    Then the result holds no diagnosis
    And the result's error names the failure

  Scenario: B159.35 The agent runs as a recursive language model and its code reaches the tools it was given
    Given a main model scripted to search the interactions, ask the second model, and submit one valid and one refused diagnosis
    And a second model that answers every call
    And a tool "interactions_search" given as a Python function
    When the diagnostic agent is asked "Where does billing fail?" for the scope "department:billing"
    Then the tool "interactions_search" was called from the interpreter with the text "refund"
    And the result holds the diagnosis "refunds issued without a lookup" with the scope "department:billing"
    And the result refuses item 2 because "a class query is one SELECT"
    And the result reports 4 iterations, 1 call to the second model and a trajectory of 4 steps
    And the result's usage has an entry for the role "lab.runner" and one for "lab.reader"
    And the result has no error

  Scenario: B159.35 The caps reach the recursive language model
    Given caps of 2 iterations, 0 calls to the second model and 500 output characters
    And a main model scripted to ask the second model in every step and never submit
    And a second model that answers every call
    When the diagnostic agent is asked "Where does billing fail?" for the scope "department:billing"
    Then the module was built with 2 iterations, 0 calls to the second model and 500 output characters
    And the result reports 2 iterations, 0 calls to the second model and a trajectory of 2 steps

  Scenario: B159.35 A server's tools are wrapped under the server's name
    Given an MCP server "interactions" that serves the tool "search"
    And a main model scripted to search the interactions, ask the second model, and submit one valid and one refused diagnosis
    And a second model that answers every call
    When the diagnostic agent is asked "Where does billing fail?" for the scope "department:billing"
    Then the agent's tools include "interactions_search"
    And the server's tool "search" was called with the text "refund"
    And the result holds the diagnosis "refunds issued without a lookup" with the scope "department:billing"

  Scenario: B159.35 The service answers a diagnosis request with the same result
    Given a main model scripted to search the interactions, ask the second model, and submit one valid and one refused diagnosis
    And a second model that answers every call
    And a tool "interactions_search" given as a Python function
    When the request is posted to the service's "/diagnose"
    Then the answer is 200
    And the answer's body is the result the agent returned

  Scenario: B159.35 A reply of prose and one fenced code block is read as the step's reasoning and code
    Given a model's reply that explains its next step and ends with one fenced block of Python
    When the agent's adapter reads it for a step's reasoning and code
    Then the reasoning is the prose and the code is the block's content

  Scenario: B159.35 A reply with no code block is still refused
    Given a model's reply that is prose only
    When the agent's adapter reads it for a step's reasoning and code
    Then the adapter refuses it

  Scenario: B159.35 The agent is told how long one step may run
    Given the limit on one step of the agent's code
    Then the limit is 30 minutes, the interpreter is made with it, and the contract states it

  Scenario: A diagnosis asked with a server narrowed to some of its tools is accepted (B159.57)
    Given a diagnose request whose memory server names the tool read alone
    Then the request is read, and the server gives the agent that tool alone
