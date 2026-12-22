Feature: The sandbox pool runs untrusted code in the stack, one call per worker
  Pre-declared workers under runsc-uds with no network serve one call each over a Unix socket
  on their own volume, then exit and are restarted by Docker. The dispatcher serves the
  runner's API from them. Offline, a worker runs as a subprocess on a temporary socket
  directory. Design note 074.

  Scenario: B074.1 A worker serves one call
    Given a pool worker on a socket directory
    When a call is made to it and answered
    Then a second connection to that worker is refused

  Scenario: B074.2 Nothing a call started outlives its answer
    Given a pool worker on a socket directory
    When a call starts a background process, binds a socket at the worker's path and writes a file beside it
    Then when the answer arrives no process the call started is alive
    And a worker started next on that directory holds only its own socket there

  Scenario: B074.3 A call past the wall clock is a timeout
    Given a pool worker with a wall clock of 1 second
    When a call loops forever
    Then the dispatcher reports the outcome "timeout"

  Scenario: B074.4 A worker that closes without answering is a violation
    Given a worker socket that accepts a call and closes without answering
    When the dispatcher calls it
    Then the dispatcher reports the outcome "violation"

  Scenario: B074.5 With every worker spent, a call waits and is then refused
    Given a pool of one worker that has already served its call
    When a call arrives with a deadline of 1 second
    Then it is refused with 503 naming the pool
    And no call ran in the spent worker

  Scenario: B074.5 A call waits for a fresh worker
    Given a pool of one worker that has already served its call
    When a fresh worker starts on its socket directory while a call waits
    Then the call runs in the fresh worker

  Scenario: B074.7 The pool answers with the runner's shape and its declared runtime
    Given a pool of one worker declared as "runsc-uds"
    When the "sha256" entry point is called through the pool's API
    Then the answer is the digest, with the outcome "ok", the runtime "runsc-uds" and a policy hash

  Scenario: B074.7 An entry point outside the built-ins is not reachable
    Given a pool of one worker declared as "runsc-uds"
    When the "os:system" entry point is called through the pool's API
    Then the answer is 404 and no worker was called

  Scenario: B074.8 Frames carry requests and answers unchanged
    Then any entry point and payload survive encoding and decoding
    And any answer survives encoding and decoding
    And a frame larger than the limit is refused

  @docker
  Scenario: B074.9 Rules and plugin suites run in a pool worker under runsc-uds
    Given the stack is up
    When the seed plugin's suite is tested through the pool
    Then it passes, and the runtime is "runsc-uds"

  @docker
  Scenario: B074.10 Code in a pool worker sees no network, socket or secret
    Given the stack is up
    When a probe runs through the pool
    Then it sees only the loopback interface, no Docker socket and no secret in its environment

  Scenario: B154.11 The pool's health names how many workers it has, a single sandbox none
    Given a pool of four worker sockets declared as "runsc-uds"
    When the pool's health is asked
    Then it names 4 workers
    And a single sandbox's health names no workers
