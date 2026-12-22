@docker
Feature: The lab agent proposes its moves through the pinned gateway, live
  The pinned agentgateway runs in Docker with a listener for the harness whose one target is
  this process's learn service at `/mcp/lab`, locked with the harness's credential and
  granted to the lab agent's key. The agent is the real module on scripted models; its `lab`
  server is the gateway's address with its key. Its proposals leave this process, pass the
  gateway's key policy and rule, and come back to the same process, which checks them against
  the session of the run. Nothing is made: the run's answer holds the accepted proposal.
  Design note 160, stage C (§5).

  Background:
    Given the pinned gateway in front of this learn service's lab server

  Scenario: B160.50, B160.52 Through the gateway, the lab agent's key lists the twelve tools, and a session that is not open is refused by the server
    When the lab agent's key lists the tools at the gateway
    Then the lab server's twelve tools are listed as "lab_<tool>", each taking "session"
    When the lab agent's key calls "lab_plan" with a session that is not open
    Then the answer is a tool error that says "is not open"

  Scenario: B160.51, B160.52 Without the gateway, or without the lab agent's key, the lab server is not reached
    When the lab server is asked directly, without the gateway's credential
    Then it is answered 403
    When another harness agent's key and no key call "lab_run_loop" at the gateway
    Then neither is answered and the lab server received no call

  Scenario: B160.65, B160.66 The agent's run corrects a refused proposal through the gateway
    Given a lab ask that holds a loop's state
    And a lab agent scripted to propose a run_loop the state refuses, read the refusal and propose the plan
    When the lab agent is asked, its lab server at the gateway
    Then the lab answer's move is the plan for the diagnosis, with the agent's reason and no error
    And the lab answer's refused proposals are "run_loop: the trial did not favour the change set cccccccccccc"
    And the lab server received the agent's two proposals from the gateway, each with the run's session id and the harness's credential
    And the refusal reached the agent's second step as the answer the check gives
    And the agent held the twelve tools with no session to pass
    And no session is open afterwards

  Scenario: B160.55 A diagnosis whose ask would be refused is refused in the run, and the agent chooses another move
    Given a lab ask that holds a loop's state and what control posts with a diagnosis, one server holding a field the request does not know
    And a lab agent scripted to propose a diagnosis, read the refusal and end the experiment run
    When the lab agent is asked, its lab server at the gateway
    Then the lab answer's move is "end_experiment_run" and no error
    And the lab answer's refused proposals start "diagnose: the diagnostic agent's ask would be refused: servers.1.narrowed: Extra inputs are not permitted"
    And no session is open afterwards
