@docker
Feature: The pinned agentgateway in front of the harness's servers, live
  The pinned agentgateway and an OpenTelemetry Collector run in Docker with the configuration
  `habitat gateway render` builds for the reference workspace with the harness's servers
  named. Behind it, in this process, are stand-ins for the env runtime's departments and for
  the harness's four servers, each listing the real servers' tool names, each refusing a
  request without the gateway's credential, and each noting what reaches it. Every refusal is
  shown beside an allowed call, so a refusal is never a broken gateway. Design note 160,
  stage A. Since stage B the harness's targets are served by a listener of their own, with
  their own keys and their own credential, and the workshop's stand-in is one of them: a
  harness key speaks to the harness's listener and a department's to the departments'.

  Background:
    Given the pinned gateway is up in front of the departments and the harness's servers

  Scenario: B160.1 A harness key lists the tools of the targets its role is granted and no other
    When each agent of the harness lists the tools with its key
    Then each is given exactly the tools of its role's targets, prefixed with the target
    And the diagnostic agent's key lists no "memory-tracker", "memory-lab", "workshop" or "lab" tool and no department's tool

  Scenario: B160.35 The workshop is listed for the performance agent's key and for no other
    When each agent of the harness lists the tools with its key
    Then the performance agent is given the workshop's seven tools as "workshop_<tool>" and no other agent one
    When the performance agent's key calls "workshop_configuration"
    Then the call is answered by the workshop's address, which was given the harness's credential
    When the diagnostic, the tracker, the lab agent's and control's keys call "workshop_configuration"
    Then each is refused by the gateway and no server receives a call

  Scenario: B160.52 The lab server is listed for the lab agent's key and for no other
    When each agent of the harness lists the tools with its key
    Then the lab agent is given the lab server's twelve tools as "lab_<tool>" and no other agent one
    When the lab agent's key calls "lab_state"
    Then the call is answered by the lab server's address, which was given the harness's credential
    When the diagnostic, the tracker, the performance agent's and control's keys call "lab_run_loop"
    Then each is refused by the gateway and no server receives a call

  Scenario: B160.1 A harness key's call outside its role's targets is refused by the gateway
    When the diagnostic agent's key calls "interactions_search"
    Then the call is answered by the interactions server, which was given the gateway's credential
    When the diagnostic agent's key calls "memory-tracker_remember", "memory-tracker_index", "memory-lab_read" and a department's tool
    Then each is refused by the gateway and no server receives a call

  Scenario: B160.1 Every agent of the harness is refused the other agents' targets
    Then every call the table of note 160 does not grant is refused by the gateway, and every call it grants is answered

  Scenario: B160.2 A department agent's key lists no harness tool and is refused one
    When a department agent lists the tools with its tool key
    Then it is given its departments' tools and no tool of a harness target
    When it calls "interactions_search", "memory_read" and "memory-tracker_remember"
    Then each is refused by the departments' listener, which knows no such target, and no server receives a call

  Scenario: B160.21 A department agent's key and a model key are no keys at the harness's listener
    When a department agent's key and a model key list the tools and call "interactions_search" at the harness's listener
    Then each is answered 401
    And no server receives a call

  Scenario: B160.21 The key canary is refused at both listeners
    When the key canary lists the tools and calls "interactions_search" at both listeners
    Then each is answered 403
    And no server receives a call

  Scenario: B160.22 A harness key is no key at the departments' listener
    When each harness key lists the tools and calls "interactions_search" and a department's tool at the departments' listener
    Then each is answered 401
    And no server receives a call

  Scenario: B160.24 The harness's listener answers at its one path
    When the diagnostic agent's key lists the tools at the harness's listener's path "/"
    Then the answer is 404
    And no server receives a call

  Scenario: B160.29 Each side is sent its own credential and never the other's
    When a department agent calls its tool and the diagnostic agent's key calls "interactions_search"
    Then the env runtime's stand-in was sent the env runtime's credential and the interactions server the harness's
    And neither was sent the other's

  Scenario: B160.3 Control's key calls index, remember and edit of the writing target and nothing else
    When control lists the tools with its key
    Then it is given "memory-tracker_edit", "memory-tracker_index" and "memory-tracker_remember" and no other
    When control's key calls "memory-tracker_read", "memory-tracker_report", "memory_read", "memory-lab_read" and "interactions_search"
    Then each is refused by the gateway and no server receives a call

  Scenario: B160.13 Control's own call of the index goes through the gateway under its key
    When control calls the memory server's index as a loop does
    Then the memory server's writing address received one call of "index" with the gateway's credential

  Scenario: B160.14 A harness agent's tool call is a span with its role, the target, the tool and the environment
    When the tracker agent's key calls "memory-tracker_remember"
    Then the gateway's span of the call names the role "harness.tracker", the target "memory-tracker", the tool "remember" and the environment "commerce-demo"
    And the access log line of the call names the role, the target and the tool and holds no argument

  # The last scenario: the stack is the feature's, and the server stays down.
  Scenario: B160.20, B160.23 A server of the harness that is down costs a department agent nothing and fails the harness's listing aloud
    When the metrics server stops answering
    Then a department agent's listing is answered with its departments' tools, as before
    And a department agent's call of its tool is still answered
    And no server of the harness received a request from the departments' listener
    And a listing is answered with an error for the diagnostic agent, never with a shorter list
    And the diagnostic agent's call of "interactions_search" is still answered
    And its call of "metrics_measure" is answered with an error
