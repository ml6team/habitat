Feature: Control runs a configuration frontier, resumes it, and refuses a changed registration
  The runner registers before any episode, tunes each arm from the same start, plays blocks
  of held-out tasks and claims; it resumes after its last recorded step, and a run whose
  registration changed is refused. Design note 123 §3.

  Scenario: B123.12 An interrupted synthetic run resumes and reports as an uninterrupted one
    Given the reference workspace with a configuration frontier "cf-check" of 2 arms
    When it runs on the synthetic world, interrupted after its third step, and runs again
    Then its report equals the report of an uninterrupted run

  Scenario: B123.4 A run whose registration changed refuses to resume
    Given the reference workspace with a configuration frontier "cf-check" of 2 arms
    And it ran on the synthetic world until its first block
    When the spec's cap changes and it runs again
    Then it is refused naming "statistics.cap"
    And nothing more was recorded

  Scenario: B123.6 On the stack each arm is tuned from the same start with its option
    Given the reference workspace on the stub with fake services and scripted rounds
    And a configuration frontier "cf-stack" of 2 arms on 3 held-out tasks
    When it runs on the stack
    Then each arm's rounds ran on its option, from the agent's start
    And every configuration played each held-out task once
    And the report names the arms by model and reasoning level

  Scenario: B123.14 A start the rollout cannot describe refuses the run before it registers
    Given the reference workspace on the stub with fake services and no episode played
    And the rollout cannot describe the agent's harness
    And a configuration frontier "cf-stack" of 2 arms on 3 held-out tasks
    When it runs on the stack
    Then it is refused naming the agent "gus" and its harness "habitat.dspy_react"
    And the frontier's run records no registration and no seed

  Scenario: B123.15 Without an active context in the workspace run, the frontier seeds its own start
    Given the reference workspace on the stub with fake services and no episode played
    And a configuration frontier "cf-stack" of 2 arms on 3 held-out tasks
    When it runs on the stack
    Then the registered start is the harness defaults' seed context and seed profile
    And both are promoted as seeds in the frontier's own run
    And the workspace run has no event

  Scenario: B123.16 With an active context in the workspace run, the frontier starts from it
    Given the reference workspace on the stub with fake services and scripted rounds
    And a configuration frontier "cf-stack" of 2 arms on 3 held-out tasks
    When it runs on the stack
    Then the registered start is the workspace run's active context and harness
    And the workspace run gained no event

  Scenario: B122.1 A frontier whose pool names a simulator the profile lacks is refused
    Given the reference workspace with a configuration frontier "cf-check" of 2 arms on the crossed pool "e4b" and "gemma26b"
    When it is loaded for the profile "local_fast"
    Then it is refused naming "gemma26b"

  Scenario: B122.17 A run whose pool changed refuses to resume
    Given the reference workspace with a configuration frontier "cf-check" of 2 arms on the crossed pool "e4b" and "qwen4b"
    And it ran on the synthetic world until its first block
    When the spec's pool changes to "e4b" alone and it runs again
    Then it is refused naming "customers"
    And nothing more was recorded

  Scenario: B122.17 On the stack every configuration meets each task's drawn member
    Given the reference workspace on the stub with fake services and scripted rounds
    And a configuration frontier "cf-stack" of 2 arms on 4 held-out tasks on the crossed pool "alpha" and "beta"
    When it runs on the stack
    Then every held-out episode started on its task's drawn member, and each play records it
    And the report shows success per member
