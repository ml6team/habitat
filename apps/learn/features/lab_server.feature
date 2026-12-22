Feature: The lab agent's moves are an MCP server of the learn service
  A session is opened when a lab ask starts its agent and closed when that run ends. The
  server at `/mcp/lab` lists a tool a move and `state`, every one taking the session's id.
  Calling a move's tool proposes the move: it is checked with the function control checks a
  move with, against the loop's state the ask holds, and for `diagnose` against the request
  the diagnostic agent's ask must validate as. The answer is "refused: <reason>" or
  "accepted: ...", and nothing is made: control makes the move the run's answer holds. The
  server answers the gateway alone. Offline: the server is reached in the process, or over
  the application with no network. Design note 160, stage C.

  Scenario: B160.50 A call for a session that is not open is refused
    Given the lab server
    When "plan" is called with a session that was never opened
    Then the call is a tool error that says "is not open"
    When a session is opened and closed, and "state" is called with its id
    Then the call is a tool error that says "is not open"
    When "stop" is called with no session
    Then the call is a tool error that says "names no session"
    When a session is opened and "verify" is called with its id
    Then the call is a tool error
    And nothing was proposed in any session

  Scenario: B160.51 The lab server answers the gateway alone
    Given the learn service started with the harness's credential
    When "/mcp/lab" is asked for its tools with no credential, with another value and with a key as its bearer
    Then each is answered 403 and no tool is listed
    When "/mcp/lab" is asked for its tools with the credential in the gateway's header
    Then the eighteen tools of the lab server are listed, each taking "session" first

  Scenario: B160.51 At its address on the gateway's network the service answers the lab server with the credential
    Given the learn service started with the harness's credential and told its address on the gateway's network
    When "/mcp/lab" is asked for its tools at that address with the credential, and without it
    Then the first is answered with the eighteen tools and the second 403
    When a lab ask is posted to that address
    Then it is answered 404 and no agent was started

  Scenario Outline: B160.53 A proposal the loop's state refuses is answered with control's reason
    Given a session whose ask holds a loop's state
    When "<move>" is proposed with <arguments>
    Then the answer is "refused: " and the reason control's check gives for it
    And the reason says "<reason>"
    And nothing is accepted

    Examples:
      | move            | arguments                           | reason                                                    |
      | run_loop        | the change set of this loop         | the trial did not favour the change set cccccccccccc      |
      | plan            | the diagnosis that has a plan       | has the plan eeeeeeeeeeee                                 |
      | review          | a record the experiment has not     | record names no diagnosis and no plan of this experiment  |
      | observe         | one play                            | observe was made 2 times in this experiment run, the most |
      | revise_strategy | a new strategy                      | as the first move of an experiment run after the first    |
      | trial           | the change set of this loop         | has had its trial                                         |
      | implement       | a plan the experiment has not       | plan names no plan of this experiment                     |

  Scenario: B160.53 A diagnosis proposed before any survey is refused
    Given a session whose ask holds a loop's state with no survey
    When "diagnose" is proposed with a scope and a question
    Then the answer is "refused: the record holds no survey: observe first"
    And nothing is accepted

  Scenario Outline: B160.54 A proposal with an argument its tool does not take, or with no reason, is refused
    Given a session whose ask holds a loop's state
    When "plan" is proposed with <what>
    Then the answer is "refused: <reason>"
    And nothing is accepted

    Examples:
      | what                               | reason                                                                            |
      | an argument "diagnosis"            | plan takes diagnoses, reason, not diagnosis                                       |
      | no reason                          | plan was proposed with no reason: plan takes diagnoses, reason, why this move now |
      | a reason of spaces                 | plan was proposed with no reason: plan takes diagnoses, reason, why this move now |

  Scenario: B160.55 A diagnosis whose ask the learn service would refuse is refused before a move is spent
    Given a session whose ask holds a loop's state and what control posts with a diagnosis, one server holding a field the request does not know
    When "diagnose" is proposed with a scope and a question
    Then the answer starts "refused: the diagnostic agent's ask would be refused: servers.1.narrowed: Extra inputs are not permitted"
    And the answer says "This is control's ask: no argument of yours changes it; choose another move"
    And nothing is accepted

  Scenario: B160.55 The diagnosis control posts today, its memory server narrowed to read, is accepted
    Given a session whose ask holds a loop's state and what control posts with a diagnosis
    When "diagnose" is proposed with a scope and a question
    Then the answer is "accepted: control makes this move when your run ends"
    When a second session is opened and "diagnose" is proposed there with a reason alone
    Then the answer is "accepted: control makes this move when your run ends"

  Scenario: B160.56 After an accepted proposal every later one is refused
    Given a session whose ask holds a loop's state
    When "plan" is proposed with the diagnosis that can be planned for
    Then the answer is "accepted: control makes this move when your run ends"
    When "plan" is proposed with the diagnosis that can be planned for
    Then the answer is "refused: a move is already accepted (plan): end your run"
    When "stop" is proposed with a reason alone
    Then the answer is "refused: a move is already accepted (plan): end your run"
    And the session's accepted proposal is the plan for that diagnosis, with its reason
    And the session's refused proposals are the two, in order

  Scenario: B160.57 An ask with no state is checked against the names of its legal moves
    Given a session whose ask holds the legal moves "review, plan, end_experiment_run, stop" and no state
    When "run_loop" is proposed with the change set of this loop
    Then the answer is "refused: the move 'run_loop' is not one that is legal now: review, plan, end_experiment_run, stop"
    When "plan" is proposed with the diagnosis that can be planned for
    Then the answer is "accepted: control makes this move when your run ends"

  Scenario: B160.58 The server's tools are the moves and the state, and a call changes its session alone
    Given the lab server
    Then its tools are the moves the lab agent may choose and "state", and no other
    And no tool is named for the gate, the partitions, the caps, the log or a verified gain
    And the modules that answer a call import nothing that reaches a service, a store or a log

  Scenario: B160.60 A legal move proposed with a reason is accepted
    Given a session whose ask holds a loop's state
    When "end_experiment_run" is proposed with a reason alone
    Then the answer is "accepted: control makes this move when your run ends"
    And the session's accepted proposal is "end_experiment_run" with the reason as its argument

  Scenario: B160.61 The state answers where the loop is, what is legal and what the run proposed
    Given a session whose ask holds a loop's state
    When "state" is called
    Then it answers the ask's position and its legal moves, nothing refused and nothing accepted
    When "run_loop" is proposed with the change set of this loop
    And "plan" is proposed with the diagnosis that can be planned for
    And "state" is called
    Then it answers the refused proposal with its reason and the accepted plan
    And the position and the legal moves are unchanged
