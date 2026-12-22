Feature: The stack runs rounds, gates and untrusted code within its trust zones
  Learning rounds reach their job API only on the network control shares with learn; the
  grader reaches env and the rollout without exposing its API to them; sandbox workers have
  no network and the native runner's hardening. Design notes 072 to 075.

  Scenario: B072.5 Only control and learn share the learning network
    When the compose file is parsed
    Then only control and learn are on the learning network
    And control's round job API binds to control's fixed address on it
    And control's services name the learn service

  Scenario: B073.4 The grader reaches env and the rollout without exposing its API to them
    When the compose file is parsed
    Then only the grader, env and the rollout are on the sealed network
    And the grader listens only on its fixed address on the grader network
    And its health check asks that address

  Scenario: B074.6 Sandbox workers have no network and the native runner's hardening
    When the compose file is parsed
    Then every sandbox worker runs under runsc-uds with no network
    And every sandbox worker has a read-only root, drops every capability, sets no-new-privileges and runs as 10001
    And every sandbox worker limits processes to 256, memory to 256 MiB without swap and /tmp to a 16 MiB noexec tmpfs
    And every sandbox worker writes no engine logs and gets no environment beyond the allow-list
    And every sandbox worker mounts its own tmpfs socket volume and the plugin suites read-only
    And the two interpreter workers are sandbox workers that mount their socket volume only
    And only the sandbox pool mounts the socket volumes
    And env, the rollout and control reach the sandbox pool
    And learn reaches the sandbox pool, which names the interpreter workers' sockets apart from the pool's

  Scenario: B075.1 The scripted model runs only in the test profile, behind the gateway
    When the compose file is parsed
    Then the scripted model runs only in the test profile
    And it shares a network only with agentgateway
    And in every workspace the test and stub profiles route every role to the fake backend
    And in every workspace no other profile routes a role to the fake backend

  Scenario: B083.12 Control reaches the gateway's model listener on the models network
    When the compose file is parsed
    Then control is on the models network
    And control resolves agentgateway to the gateway's fixed address on the models network

  Scenario: B097.6 The grader reaches the gateway on a network it shares with the gateway alone
    When the compose file is parsed
    Then only the grader and agentgateway are on the judging network, which is internal with a fixed subnet
    And the grader resolves agentgateway to the gateway's fixed address on the judging network
    And gateway-config renders the gateway with the judging network's subnet

  Scenario: B097.7 The sealed zone keeps its members and the grader its one listening address
    When the compose file is parsed
    Then only the grader, env and the rollout are on the sealed network
    And the grader listens only on its fixed address on the grader network

  # Design note 150 §10 withdrew B097.8 (control on Langfuse's web API): no Langfuse is part
  # of the stack.
  Scenario: B150.44 No Langfuse service, network or volume exists, whatever profile is started
    When the compose file is parsed
    Then no service, network or volume of any profile names Langfuse, and no other compose file is included
    And no service is given a profile named observability
    And the collector's default configuration has no Langfuse exporter and no advisory pipeline
    And the Langfuse pipeline is an optional file with the sealed filter, the episode as its session and its exporter
    And no workspace switches the Langfuse pipeline on or links a Langfuse
    And the Makefile has no target that needs a Langfuse

  Scenario: B097.9 Control's judges are off unless the shell names a host
    When the compose file is parsed
    Then control's environment sets HABITAT_JUDGES to off unless the shell sets it
    And control's LANGFUSE_URL is the shell's, and names no service of the stack
    And control takes the Langfuse project keys from the shell

  Scenario: B124.17 The tunnel's local ports are free: no server port is one compose publishes
    When the compose file is parsed
    Then no server port in the reference workspace's models is a host port compose publishes

  Scenario: B130.7 The gateway's keys last a week
    When the compose file is parsed
    Then the gateway configuration renders its keys for 168 hours

  Scenario: B160.5 The harness's servers share a network with the gateway alone
    When the compose file is parsed
    Then only agentgateway, the harness's four servers and the adapters server are on the harness network, which is internal
    And each of them has a fixed address of its own on it, so a restarted server is found where it was
    And every harness server holds the harness-token secret and reads it as the gateway's credential
    And agentgateway holds the gateway-token secret and the harness-token secret, and the render names both
    And the gateway's render and control both name the four harness servers and the adapters server at their addresses, and the workshop and the lab server at learn's
    And learn shares no network with a harness server
    And no service's environment names a harness server's MCP address

  Scenario: B160.41 The learn service's workshop shares a network with the gateway alone
    When the compose file is parsed
    Then only agentgateway and learn are on the harness-learn network, which is internal, each at a fixed address
    And learn holds the harness-token secret, reads it as the gateway's credential and is told its address there
    And the render and control name the workshop at that address, and control the harness's listener
    And the render and control name the lab server at that address too (B160.73)
