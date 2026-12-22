Feature: Untrusted code runs behind a boundary that holds no secrets
  Model-written components and code candidates run in fresh gVisor containers
  with no network, no keys and no Docker socket. The command line is a pure
  function of the spec, so the boundary can be tested without Docker.
  Design note 006.

  Scenario: B006.1 The command line is always hardened
    Given any valid sandbox spec
    When its command line is built
    Then it never mounts the Docker socket and never runs privileged, on the host network or in the host pid namespace
    And it always drops all capabilities, sets no-new-privileges and a read-only root

  Scenario: B006.2 The Docker socket cannot be mounted
    Given a sandbox spec that mounts the Docker socket
    When it is validated
    Then it is refused

  Scenario: B006.3 No credentials cross the boundary
    Given a sandbox spec with the environment variable "GEMINI_API_KEY"
    When it is validated
    Then it is refused
    And the message does not contain the variable's value

  Scenario: B006.4 Images are pinned by digest
    Given a sandbox spec whose image has a tag but no digest
    When it is validated
    Then it is refused

  Scenario: B006.5 gVisor is not silently replaced
    Given a sandbox spec that asks for runsc
    And an engine without runsc
    When a call is started
    Then it is refused and no container starts

  @docker
  Scenario: B006.6 No network means no network
    Given a sandbox with network none
    When code inside it connects to the metadata address, the host's Ollama port and a public name
    Then every attempt fails

  @docker
  Scenario: B006.7 The key canary stays outside
    Given a fake key in the caller's own environment
    When a sandbox call dumps its environment and /proc
    Then the fake key appears nowhere in the output

  @docker
  Scenario: B006.8 Runaway code is stopped
    Given a sandbox call that sleeps past its wall-clock limit
    When it is executed
    Then it is reported as a timeout
    And its container no longer exists

  Scenario: B006.9 Equal specs have equal policy hashes
    Given two equal sandbox specs
    Then their policy hashes are equal
    And changing any field changes the hash

  @docker
  Scenario: B006.10 A worker call returns data and leaves nothing behind
    Given a sandbox spec with runsc
    When the worker is called with a payload
    Then the response comes back
    And the container no longer exists
