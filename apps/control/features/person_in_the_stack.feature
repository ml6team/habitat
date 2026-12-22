Feature: The simulated person runs in the stack as a job and answers through the one door
  `make autopilot` starts a person job beside the autopilot; the orchestrator runs it like any
  job, so it survives a restart of the stack. It answers the open requests a simulated person
  may answer, through the entry point every answerer uses, scripted from a fixture or as the
  workspace's personas through agentgateway; a real person can answer any request first.
  Design notes 083 and 084.

  Scenario: B083.5 One person job per run
    Given a person job serving the workspace run
    When another person job is submitted for the workspace run
    Then nothing is submitted, and the command names the job serving it

  Scenario: B083.2 A real person answers first: the simulated person loses cleanly
    Given a workspace run with a supervised recommendation waiting with its request
    And a real person approves it while the scripted person's answer is on its way
    When the person job ticks once
    Then the scripted person's answer is refused, and nothing of it is recorded
    And the attempt is recorded as lost
    And the candidate is active by the real person's approval

  Scenario: B083.6 A run a working day holds is skipped without waiting
    Given a workspace run with a handed-off episode and its request
    And a working day holds the run's log
    When the person job ticks once
    Then it returns at once, saying it skipped the held run
    When the day lets go of the log and the person job ticks once
    Then the handoff's request is answered by "person.scripted" as a simulated person

  Scenario: B083.9 A person job stopped and started again loses no request and answers none twice
    Given the real orchestrator running a scripted person job on the workspace run, between two ticks
    And a handed-off episode's request raised while it waits for its next tick
    When the orchestrator is stopped
    Then the person job exited 75 and is queued again
    When a supervised recommendation's request is raised while it is down
    And a new orchestrator runs until both requests are answered
    Then each request was answered once, by "person.scripted" as a simulated person
    And the run's log checks clean

  @checkout
  Scenario: B084.1 habitat validate refuses a persona that may answer plugins
    Given the workspace has a persona whose routes name "plugins"
    When habitat validate runs on the workspace
    Then it fails on the personas stage naming the persona's file and "routes"

  Scenario: B084.10 The personas answer through a stand-in gateway, with their digests
    Given a workspace run with a supervised recommendation waiting with its request
    And a handed-off episode with its request in the same run
    And an OpenAI-compatible server standing in for the gateway, answering the desk reviewer "rework" and the gate approver "approve"
    When the person job ticks once in model mode
    Then each call named its persona's own role as the model, with that role's key
    And the decision is approved by "person.gate_approver" and the episode reviewed "rework" by "person.desk_reviewer", each with its persona's digest
    And the run's log checks clean

  Scenario: B084.2 A garbled answer leaves the request open and is recorded as a failed attempt
    Given a workspace run with a handed-off episode and its request
    And an OpenAI-compatible server standing in for the gateway, answering "I would say it is fine."
    When the person job ticks once in model mode
    Then the handoff's request is open
    And the attempt is recorded as unparsed, saying the answer holds no JSON object

  Scenario: B093.9 A model-mode attempt names its persona's role and the job's profile
    Given a workspace run with a handed-off episode and its request
    And an OpenAI-compatible server standing in for the gateway, answering the desk reviewer "ok" and the gate approver "approve"
    When the person job ticks once in model mode
    Then the answered attempt names the role "person.desk_reviewer" and the profile "local", beside its usage

  Scenario: B122.7 A panel of two that disagrees on the desk records a split and leaves the request open
    Given a workspace run with a handed-off episode and its request
    And a second persona "desk_checker" on the review desk
    And an OpenAI-compatible server standing in for the gateway, answering the desk reviewer "ok" and the desk checker "rework"
    When the person job ticks once in model mode
    Then the handoff's request is still open for a real person
    And the panel's split records "desk_reviewer" as "ok" and "desk_checker" as "rework", each answer with its persona's digest

  Scenario: B122.8 A panel of two that agrees gives the verdict
    Given a workspace run with a handed-off episode and its request
    And a second persona "desk_checker" on the review desk
    And an OpenAI-compatible server standing in for the gateway, answering the desk reviewer "rework" and the desk checker "rework"
    When the person job ticks once in model mode
    Then the episode is reviewed "rework" by "person.desk_checker" for the panel
