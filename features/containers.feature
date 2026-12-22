Feature: Trust zones are enforced by networks and runtimes
  Only the gateway holds provider keys, untrusted services run under gVisor on
  internal networks, and no container holds the Docker socket. Design notes 009 and 038.

  Scenario: B009.1 Only the gateway gets provider keys
    When the compose file is parsed
    Then no service except agentgateway receives the provider env file or a provider key variable

  Scenario: B009.2 No container can control Docker
    When the compose file is parsed
    Then no service mounts the Docker socket, runs privileged or uses host networking

  Scenario: B009.3 Untrusted services run under gVisor on internal networks
    When the compose file is parsed
    Then the rollout and sandbox services use a gVisor runtime, runsc or runsc-uds
    And they attach only to internal networks

  Scenario: B009.4 The gateway is the only way out
    When the compose file is parsed
    Then agentgateway is the only service on a non-internal network that other app services can reach, besides the published ports of control

  Scenario: B009.5 Third-party images are pinned
    When the compose file is parsed
    Then every image is pinned by digest or built from this repository

  Scenario: B009.6 Images run as non-root
    When each app Dockerfile is parsed
    Then its runtime stage sets a non-root user

  Scenario: B038.1 The orchestrator runs jobs without controlling Docker
    When the compose file is parsed
    Then control runs the orchestrator
    And no service mounts the Docker socket, runs privileged or uses host networking
    And the rollout and sandbox services use a gVisor runtime, runsc or runsc-uds
    And agentgateway is the only service on a non-internal network that other app services can reach, besides the published ports of control

  Scenario: B038.2 Published ports are local only
    When the compose file is parsed
    Then every published port is bound to 127.0.0.1

  Scenario: B038.6 The gateway reaches env only on the tools network
    When the compose file is parsed
    Then the gateway's address for env is an alias env has on the tools network alone

  @docker
  Scenario: B009.7 Rollout workers reach only the gateway
    Given the core services are up
    When a rollout container connects to a public address and to the gateway
    Then the public connection fails
    And the gateway connection succeeds

  @docker
  Scenario: B009.8 The offline suite runs inside the image
    When an app's test image is built
    Then its offline suite passes

  @docker
  Scenario: B009.9 The control image replays out of the box
    When the control image starts with no environment
    Then it serves the sample replay on port 8080
    And habitat doctor runs inside it

  Scenario: B057.6 The build context leaves out host installs, runs and build output
    When the Docker build context's ignore file is parsed
    Then it leaves out every node_modules, runs/, .venv and the frontend's build output

  Scenario: B057.7 The control image serves the baked sample run by default
    When the control Dockerfile is parsed
    Then its default command replays the baked sample run on all interfaces on port 8080
    And it copies the sample run's whole directory into the image
    And the build context the control image reads sends every file of the sample run

  Scenario: B097.10 The control image holds evalsync in its own environment
    When the control Dockerfile is parsed
    Then a stage syncs apps/evalsync's own lock into /opt/evalsync
    And the runtime stage copies /opt/evalsync from that stage and names its interpreter in HABITAT_EVALSYNC_PYTHON

  Scenario: B100.6 The control image holds envsearch in its own environment
    When the control Dockerfile is parsed
    Then a stage syncs apps/envsearch's own lock into /opt/envsearch, with git for its EnvHarness source
    And the runtime stage copies /opt/envsearch from that stage and names its interpreter in HABITAT_ENVSEARCH_PYTHON
    And the control image's build context holds every source its stages copy from the repository

  @docker
  Scenario: B100.6 The built control image runs environment rounds in its own envsearch environment
    Given the control image is built
    When an environment round is submitted to the orchestrator inside it
    Then it is queued, not refused for running only on the host
    And envsearch's own interpreter in the image imports the search

  Scenario: B097.13 Every path an app image copies from the build context reaches it
    When each app Dockerfile and the ignore file its build reads are parsed
    Then every path a stage copies from the build context is sent by that ignore file

  Scenario: B077.9 The trace store keeps every span, sealed episodes' included
    When the collector's configuration is parsed
    Then the pipeline that writes the trace store has no processor that drops spans

  Scenario: B078.9 The key canary is planted in the rollout and known to the gateway's renderer only
    When the compose file is parsed
    Then the rollout's environment comes from runs/secrets/rollout.env
    And only gateway-config mounts the key-canary secret, and its render reads the canary file
    And no other service reads runs/secrets/rollout.env

  Scenario: B076.6 Only the gateway and the env runtime hold the gateway's credential
    # Design note 160's stage A added the learning harness's four servers to the holders;
    # its stage B gave them a credential of their own, so this is the check of note 076 again.
    When the compose file is parsed
    Then agentgateway and env mount the gateway-token secret, env names it in HABITAT_GATEWAY_TOKEN_FILE, and no other service mounts it

  Scenario: B160.30 Only the gateway and the harness's servers hold the harness's credential
    When the compose file is parsed
    Then agentgateway, the five dataset servers and learn mount the harness-token secret, each server names it in HABITAT_GATEWAY_TOKEN_FILE, and no other service mounts it
    And no server of the harness mounts the gateway-token secret
