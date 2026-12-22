Feature: The workshop is an MCP server of the learn service
  The performance agent's bench is opened when its ask starts its agent and closed when that
  run ends. Its tools are served at `/mcp/workshop`, every one taking the bench's id, which
  the runner binds so that the agent's code calls `workshop_configuration()` as before. The
  server answers the gateway alone, and the gateway reaches nothing else of the service.
  Offline: the models are scripted and the server is reached in the process, or over the
  application with no network. Design note 160, stage B.

  Scenario: B160.31 A call for a bench that is not open is refused
    Given the workshop server and a learner that must not be asked
    When "configuration" is called with a bench that was never opened
    Then the call is a tool error that says "is not open"
    When a bench is opened and closed, and "optimise_instructions" is called with its id
    Then the call is a tool error that says "is not open"
    When "check" is called with no bench
    Then the call is a tool error that says "names no bench"
    And no model was built and no learner was asked

  Scenario: B160.32 A plan's bench offers the configuration alone
    Given the workshop server and a learner that must not be asked
    And a bench opened for a plan
    When "configuration" is called with its id
    Then the call answers the agent's configuration
    When each of the other six tools is called with its id
    Then each call is a tool error that says "offers configuration alone"
    And no model was built and no learner was asked

  Scenario: B160.33 The workshop answers the gateway alone
    Given the learn service started with the harness's credential
    When "/mcp/workshop" is asked for its tools with no credential, with another value and with a key as its bearer
    Then each is answered 403 and no tool is listed
    And "/healthz" answers 200
    When "/mcp/workshop" is asked for its tools with the credential in the gateway's header
    Then the seven tools of the workshop are listed, each taking "bench" first

  Scenario: B160.33 Started with no credential the workshop answers every caller and says so once
    Given the learn service started with no credential
    When "/mcp/workshop" is asked for its tools with no credential
    Then the seven tools of the workshop are listed, each taking "bench" first
    And the log says once that the workshop is not locked

  Scenario: B160.34 At its address on the gateway's network the service answers the workshop and its health alone
    Given the learn service started with the harness's credential and told its address on the gateway's network
    When a plan, an implement, a diagnose and a round are posted to that address, and its API document is asked for
    Then each is answered 404 and no agent and no round was started
    And "/healthz" answers 200 at that address
    And "/mcp/workshop" lists its tools at that address with the credential, and answers 403 without it
    When an implement is posted to another address of the service
    Then it is answered as before

  Scenario: B160.36 A bench is open while its agent runs and closed when the run ends
    Given an implement ask and a performance agent scripted to read the configuration and submit a change set
    When the performance agent is asked for a change set twice
    Then a bench was open during each run, with an id of 32 hexadecimal characters
    And the two ids differ
    And no bench is open afterwards
    And nothing of a bench was written to the service's data directory

  Scenario: B160.36 A bench is closed when the agent fails, and none is opened for an ask that cannot be run
    Given an implement ask and a performance agent whose model cannot be reached
    When the performance agent is asked for a change set
    Then the answer holds an error and no bench is open afterwards
    Given an implement ask with no plan and nothing to start from
    When the performance agent is asked for a change set
    Then the answer holds an error and no bench was opened

  Scenario: B160.37 With a workshop server in its ask the agent holds the same tools, bound to its bench
    Given an implement ask whose servers hold "workshop"
    And a performance agent scripted to read the configuration, check a change set and submit it
    When the performance agent is asked for a change set
    Then the agent's workshop tools are the seven, from the server, and none shows a "bench" argument
    And every call the server received carried the run's bench id
    And the configuration the agent read is the one the function answers
    And the workshop's check answered the agent with no problem, as the function does
    And the change set is the one submitted

  Scenario: B160.37 A plan's ask is given the configuration alone from the server
    Given a plan ask whose servers hold "workshop", narrowed to "configuration"
    And a performance agent scripted to read the configuration and submit a plan
    When the performance agent is asked for a plan
    Then the agent's workshop tools are "workshop_configuration" alone
    And the bench that was open offered "configuration" alone
    And the plan is returned

  Scenario: B160.38 A learner started through the server counts under the agent's cap
    Given an implement ask whose servers hold "workshop"
    And a token cap of 300 tokens on the performance agent
    And a context learner and a performance agent scripted to ask it through the workshop
    When the performance agent is asked for a change set
    Then the implement answer's error is "token cap of 300 reached after 1 iterations"
    And the answer's usage counts the learner's calls beside the agent's

  Scenario: B160.39 Without a workshop server the agent holds the same functions in the process
    Given an implement ask and a performance agent scripted to read the configuration and submit a change set
    When the performance agent is asked for a change set
    Then the agent's workshop tools are the seven, from the process
    And a bench was open during the run and is closed afterwards
