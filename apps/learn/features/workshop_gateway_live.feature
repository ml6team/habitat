@docker
Feature: The performance agent reaches its workshop through the pinned gateway, live
  The pinned agentgateway runs in Docker with a listener for the harness whose one target is
  this process's learn service at `/mcp/workshop`, locked with the harness's credential and
  granted to the performance agent's key. The agent is the real module on scripted models; its
  `workshop` server is the gateway's address with its key. Its calls leave this process, pass
  the gateway's key policy and rule, and come back to the same process, which answers them
  from the bench of the run. Design note 160, stage B (§4).

  Background:
    Given the pinned gateway in front of this learn service's workshop

  Scenario: B160.31 Through the gateway, a call for a bench that is not open is refused by the workshop
    When the performance agent's key lists the tools at the gateway
    Then the workshop's seven tools are listed as "workshop_<tool>", each taking "bench"
    When the performance agent's key calls "workshop_configuration" with a bench that is not open
    Then the answer is a tool error that says "is not open"

  Scenario: B160.33, B160.35 Without the gateway, or without the performance agent's key, the workshop is not reached
    When the workshop is asked directly, without the gateway's credential
    Then it is answered 403
    When another harness agent's key and no key call "workshop_configuration" at the gateway
    Then neither is answered and the workshop received no call

  Scenario: B160.37 The agent's run reads its configuration and checks its change set through the gateway
    Given a performance agent scripted to read the configuration, check a change set and submit it
    When the performance agent is asked for a change set, its workshop at the gateway
    Then the change set is the one submitted
    And the workshop received the agent's two calls from the gateway, each with the run's bench id and the harness's credential
    And the configuration and the check's answer reached the agent as the values the functions answer
    And no bench is open afterwards

  Scenario: B160.38 A learner started through the gateway counts under the agent's cap
    Given a context learner and a performance agent scripted to ask it through the workshop
    When the performance agent is asked for a change set under a cap of 300 tokens, its workshop at the gateway
    Then the implement answer's error is "token cap of 300 reached after 1 iterations"
    And the answer's usage holds the learner's calls
