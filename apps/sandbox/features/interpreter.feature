Feature: An agent's code runs in a sandbox worker that keeps its namespace
  The agents of the learning harness write Python that an interpreter runs. The interpreter is
  one more kind of sandbox session: a worker reserved for it starts one child process that keeps
  a namespace across the run's steps; a tool the code calls crosses as a frame and runs outside
  the sandbox; `SUBMIT` ends a step with a final value. Offline, the server runs on a socket
  pair or a pool worker runs as a subprocess. Design note 159, "The interpreter is a sandbox
  worker".

  Scenario: B159.40 A tool the step was not given is an error in the code
    Given an interpreter session
    When a step calls "lookup" and was given only "search"
    Then the step answers an error naming "lookup"
    And no request left the sandbox

  Scenario: B159.40 A tool's answer larger than 1 MiB reaches the code as an error
    Given an interpreter session
    When a step calls "search" and catches what it gets
    And the tool's answer is larger than 1 MiB
    Then the code caught an error saying "larger than 1 MiB"

  Scenario: B159.40 A tool's answer that is not a value or an error reaches the code as an error
    Given an interpreter session
    When a step calls "search" and catches what it gets
    And the tool's answer is malformed
    Then the code caught an error saying "malformed"

  Scenario: B159.40 A tool's answer that is not JSON reaches the code as an error
    Given a dispatcher over 1 plugin worker and 1 interpreter worker
    And an interpreter session opened through it
    When a step calls "search" and catches what it gets, through the dispatcher
    And the tool's answer holds a NaN
    Then the dispatcher's step printed an error saying "not JSON"

  Scenario: B159.41 A step that computes past the step clock loses its process, and the session goes on
    Given an interpreter session with a step clock of 1 second
    And a step that set the variable "kept"
    When a step loops forever
    Then the step answers "restarted" and says the variables are gone
    And in the next step "kept" is not defined

  Scenario: B159.41 A session past its lifetime is lost
    Given a dispatcher whose interpreter sessions live 1 second
    And an interpreter session opened through it
    When the lifetime has passed
    Then a step through the dispatcher answers 410

  Scenario: B159.43 Variables, imports and functions persist from one step to the next
    Given an interpreter session
    When a step sets a variable, imports a module and defines a function
    Then a later step uses all three and prints the result

  Scenario: B159.43 A tool's result returns to the code, and what the code prints returns
    Given an interpreter session
    When a step calls "search" with a positional and a keyword argument and prints its result
    Then the request names the tool and both arguments
    And after the answer the step's output is the tool's result

  Scenario: B159.43 Tool calls from several threads are answered one at a time
    Given an interpreter session
    When a step calls "search" from four threads at once
    Then each request arrives only after the one before it was answered
    And the step prints the four results

  Scenario: B159.43 SUBMIT ends the step with its fields
    Given an interpreter session
    When a step prints, calls SUBMIT with its two fields, and has more code after it
    Then the step answers final with the two fields and nothing after SUBMIT ran
    And a SUBMIT without one of the fields is an error in the code

  Scenario: B159.43 Each session gets a fresh worker, which ends when the session closes
    Given a dispatcher over 1 plugin worker and 1 interpreter worker
    And an interpreter session opened through it
    When two steps run through the dispatcher and the session is closed
    Then the second step saw the first step's variable
    And the interpreter worker has exited and the session is gone

  Scenario: B159.44 Interpreter sessions hold the interpreter workers and never a plugin worker
    Given a dispatcher over 1 plugin worker and 2 interpreter workers
    When two interpreter sessions are opened
    Then each holds an interpreter worker and the plugin worker is untouched
    And a third is refused with 503 within the wait
    And a plugin session opens on the plugin worker

  Scenario: B159.44 A socket named for both pools is refused, and no interpreter workers means 503
    Then an environment naming one socket for both pools is refused
    And a dispatcher without interpreter workers answers 503 on the interpreter routes

  @docker
  Scenario: B159.38 Code in the interpreter finds no network, no credential and no file of its caller
    Given an interpreter session in a hardened container, with a fake key and a file on the caller's side
    When a step opens connections, dumps its environment and /proc, and reads the caller's file
    Then every connection fails
    And the fake key and the file's content appear nowhere in what the step returns
