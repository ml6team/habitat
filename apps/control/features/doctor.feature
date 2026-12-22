Feature: habitat doctor says what this machine can run, and why not
  The doctor probes the machine and decides with a pure function. It enforces
  that provider keys live only in the gateway, and never prints a secret.
  Design note 004.

  Scenario: B004.1 A provider key in the orchestrator fails the check
    Given every probe succeeds
    And OPENAI_API_KEY is set in the orchestrator's environment
    When the doctor runs
    Then the "keys only in the gateway" check fails and names OPENAI_API_KEY
    And the exit code is 1

  Scenario: B004.2 No environment value is ever printed
    Given every probe succeeds
    And the environment holds secret-looking values
    When the doctor runs in table form and in JSON form
    Then neither output contains any environment variable value

  Scenario: B004.3 Missing gVisor is a warning, and the backend says runc
    Given every probe succeeds
    But the Docker engine has no runsc runtime
    When the doctor runs
    Then the sandbox check warns that untrusted code would run under runc
    And the reported sandbox backend is "runc"

  Scenario: B004.4 Without Ollama the local profile cannot run
    Given every probe succeeds
    But Ollama is unreachable
    When the doctor runs
    Then the local profile is not runnable because Ollama is unreachable
    And the replay profile is runnable

  Scenario: B004.5 A missing model is named
    Given every probe succeeds
    But Ollama lacks the model "gemma4:e2b"
    When the doctor runs
    Then the local profile is not runnable and the reason names "gemma4:e2b"

  Scenario: B124.10 Every profile on Ollama has its models checked, options included
    Given every probe succeeds
    But Ollama lacks the model "qwen3.5:2b-16k"
    And the workspace's "local_fast" profile reaches it only through an option
    When the doctor runs
    Then the "local_fast" profile is not runnable and the reason names "qwen3.5:2b-16k"
    And the "local" profile is runnable

  Scenario: B122.4 A simulator on Ollama is among the models its profile needs
    Given the reference workspace with a "local" simulator on "granite4:3b-16k"
    When the doctor reads the workspace's needs
    Then the "local" profile needs "granite4:3b-16k"

  Scenario: B124.10 The reference workspace's local profiles are each checked
    Given every probe succeeds
    And the reference workspace's needs
    When the doctor runs
    Then the profiles "local", "local_fast" and "local_smoke" are each in the report

  Scenario: B004.6 A silent gateway is a warning, and the doctor still finishes
    Given every probe succeeds
    But the gateway does not answer
    When the doctor runs against the real probes
    Then the gateway check warns with a timeout reason
    And the local, fast and cloud profiles are not runnable
    And the doctor finishes within ten seconds

  Scenario: B004.7 A healthy machine can run every profile it has hardware for
    Given every probe succeeds
    And the workstation profile's server does not answer
    When the doctor runs
    Then the profiles replay, test, local, fast and cloud are runnable
    And the workstation profile is not runnable
    And the exit code is 0

  Scenario: B004.8 JSON output is machine-readable
    Given every probe succeeds
    When the doctor runs in JSON form
    Then the output parses as JSON with checks, sandbox and profiles

  Scenario: B004.9 A stray .env file is flagged
    Given every probe succeeds
    But a .env file sits in the repository
    When the doctor runs
    Then a check warns that tau2 would load the .env file

  # Design note 124, amendment §4: the doctor checks the servers, not CUDA.

  Scenario: B124.18 A server that does not answer makes its profile not runnable, naming it
    Given every probe succeeds
    And the reference workspace's needs
    And every "workstation_fast" server answers with its model but "ws_q2b", which does not answer
    When the doctor runs
    Then the "workstation_fast" profile is not runnable and the reason names "ws_q2b"

  Scenario: B124.18 A server that lists another model makes its profile not runnable, naming both
    Given every probe succeeds
    And the reference workspace's needs
    And every "workstation_fast" server answers with its model but "ws_e4b", which lists "gemma4:e2b-16k"
    When the doctor runs
    Then the "workstation_fast" profile is not runnable and the reason names "ws_e4b lacks model gemma4:e4b-16k"

  Scenario: B124.18 Servers that answer with their models make the profile runnable, CUDA or not
    Given every probe succeeds
    And the reference workspace's needs
    And every "workstation_fast" server answers with its model
    When the doctor runs
    Then the "workstation_fast" profile is runnable

  Scenario: B124.18 Outside a container the doctor probes the tunnel's local end
    Given the reference workspace's needs, read outside a container with WS_Q2B_BASE_URL set to "http://10.0.0.9:8193/v1"
    Then "ws_q4b" is probed at "http://localhost:8191/v1" and "ws_q2b" at "http://10.0.0.9:8193/v1"

  Scenario: B124.18 The probe reads the server's model list
    Given a server whose models list "qwen3.5:4b-16k"
    When it is probed
    Then the probe lists "qwen3.5:4b-16k"

  Scenario Outline: B004.10 The gateway's readiness is probed where the gateway is
    Given the environment sets <variables>
    Then the gateway's readiness is probed at "<url>"

    Examples:
      | variables                                                                   | url                                         |
      | nothing                                                                     | http://localhost:15021/healthz/ready        |
      | HABITAT_GATEWAY_URL=http://agentgateway:4000                                | http://agentgateway:15021/healthz/ready     |
      | HABITAT_GATEWAY_URL=http://agentgateway:4000 HABITAT_GATEWAY_READY_URL=http://gw:9/r | http://gw:9/r                  |
