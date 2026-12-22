Feature: The simulated person answers a gate a person runs, with no autopilot
  Replaces B083.11 (the autopilot and the scripted person). A gate run by hand in supervised
  mode waits for a person; the scripted person job answers its request, and the decision
  records who answered. The services are fakes. Design notes 083 and 121.

  Scenario: B121.5 A gate run by hand is answered by the scripted person
    Given fake services and the real orchestrator on a workspace with a proposed context for ava
    And a scripted person job serving the workspace run
    When a person runs the context gate on that candidate in supervised mode
    Then the gate's decision was answered through its request by "person.scripted" as a simulated person, with its digest
    And the candidate is the agent's active context
    And no autopilot job exists
    And the scorecard counts the decision as decided by people, none of them real
