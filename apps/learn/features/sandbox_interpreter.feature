Feature: An agent's code runs in the sandbox, and its tools run in the learn service
  The interpreter of a recursive language model is a session of the stack's sandbox, reached
  over its HTTP API: each step's code is posted to it, a tool the code calls is run in the learn
  service and its result posted back, and `SUBMIT` ends the run. It fails closed: without a
  worker, or once the sandbox loses the session, the run ends with an error and nothing runs
  locally in its place. The sandbox here is a stand-in of its API, scripted or backed by the
  sandbox's own interpreter server in this process; the models are scripted. Design note 159,
  "The interpreter is a sandbox worker".

  Scenario: B159.39 No free interpreter worker ends the run before any model is called
    Given a sandbox whose interpreter workers are all held
    When a recursive language model runs on the sandbox interpreter
    Then the run ends with an interpreter error saying "no interpreter worker of the sandbox is free"
    And the main model was called 0 times
    And no step's code was run anywhere

  Scenario: B159.39 A sandbox that loses the session ends the run, and no model is called after it
    Given a sandbox that loses its session at step 2
    When a recursive language model runs on the sandbox interpreter
    Then the run ends with an interpreter error saying "the sandbox lost the interpreter's session (410)"
    And the main model was called 2 times
    And the interpreter refuses another step without asking the sandbox

  Scenario: B159.39 A sandbox that stops answering ends the run
    Given a sandbox that stops answering at step 2
    When a recursive language model runs on the sandbox interpreter
    Then the run ends with an interpreter error saying "the sandbox stopped answering"
    And the main model was called 2 times

  Scenario: B159.39 A step past the learn service's limit ends the run and closes the session
    Given a sandbox whose step asks for a tool that takes longer than the step limit
    When the interpreter runs the step
    Then the step ends with an interpreter error saying "a step ran for more than 30 s"
    And the session was closed

  Scenario: B159.43 A step's ends map to the module's values and errors
    Given a sandbox scripted to answer a result, nothing printed, a final, a syntax error, an error and a restart
    When the interpreter runs six steps
    Then they are the printed text, nothing, the final output, a syntax error and two execution errors
    And each step named the interpreter's tools and the fields of SUBMIT

  Scenario: B159.43 State persists, a tool runs in the learn service, and SUBMIT ends the run
    Given the sandbox's own interpreter server behind a stand-in of its API
    And a tool "lookup" given as a Python function
    When a recursive language model looks up, asks the second model about what it kept, and submits
    Then the tool ran in this process with the question
    And the second model was asked about the first step's variable
    And the answer is what SUBMIT was given
    And the session was closed and its worker freed

  Scenario: B159.43 The code's own failures return to it and the session goes on
    Given the sandbox's own interpreter server behind a stand-in of its API
    And a tool "lookup" given as a Python function
    When the interpreter runs a syntax error, a failing tool, a tool whose result is not JSON and a tool it was not given
    Then each is an error for the model to read, none ends the session
    And a variable set before them is still there

  Scenario: B159.44 A third run at once waits and ends without a worker
    Given the sandbox's own interpreter server behind a stand-in of its API
    When two interpreters hold its two workers and a third starts
    Then the third ends with an interpreter error saying "no interpreter worker of the sandbox is free"
    And after one is shut down another starts
