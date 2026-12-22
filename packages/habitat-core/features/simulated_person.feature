Feature: The simulated person answers only what people may delegate, once, and says which version it was
  A job in the stack answers open requests whose answerers include a simulated person, through
  the one entry point every answerer uses. What it answers next is a pure plan of the log, its
  script or personas and its failures so far; every answer carries its digest on the actor.
  Design note 083.

  Scenario: B083.1 Requests only real people may answer are skipped
    Given a run with a handed-off episode, a supervised recommendation and a plugin that passed its suite
    And their requests were raised with only real people allowed on the review desk
    When the scripted person plans
    Then it plans an answer to the decision's request only
    And it skips the handoff's and the plugin's requests, saying only a real person may answer them

  Scenario: B083.3 A sealed episode is never answered
    Given a run with an open review request on an episode whose start names the sealed split
    When the scripted person plans
    Then it plans nothing
    And it skips the request, saying sealed episodes stay in the grader's zone

  Scenario: B083.4 A request the person failed on three times is left to a real person
    Given a run with a supervised recommendation and its request
    And the scripted person's answer to it was refused 3 times under its digest
    When the scripted person plans
    Then it plans nothing
    And it skips the request, leaving it to a real person
    When the scripted person's script changes and it plans again
    Then it plans an answer to the decision's request

  Scenario: B083.4 Lost races and unreachable models use no attempt
    Given a run with a supervised recommendation and its request
    And the scripted person's attempts on it were lost twice and found the model unreachable 5 times
    When the scripted person plans
    Then it plans an answer to the decision's request

  Scenario: B083.7 Only a simulated person's actor carries a digest
    When an actor of each kind but a simulated person is given a digest
    Then each is refused
    And an envelope recorded before this note keeps its hash

  Scenario: B083.7 A simulated person's answer names its version
    Given a run with a supervised recommendation and its request
    When the scripted person's answer is recorded with its script's digest
    Then the run's log checks clean
    And the request's row names "person.scripted" and the script's digest

  Scenario: B083.7 A script's digest changes with its content
    When the digest of a script is computed twice
    Then both are equal
    And a script with another rule has another digest

  Scenario: B083.8 The scripted person job runs habitat person serve, claims no slot and holds its runs
    Given a scripted person job serving the runs "library-desk" and "desk-floor" every 10 seconds
    When its command line is built
    Then it runs "person serve" with both runs, the script and the interval
    And it claims no model slot and holds "person:desk-floor+library-desk" as its run

  Scenario: B083.8 The model person job names its personas
    Given a model person job serving the run "library-desk" with the personas "desk_reviewer" and "gate_approver"
    When its command line is built
    Then it runs "person serve" with the run and both personas
    And it claims no model slot

  Scenario: B083.8 A person job has one mode
    When a person job is made with both a script and personas
    Then it is refused

  Scenario: B083.10 The first answer wins, whoever answers
    Given any interleaving of raised requests, real people's answers and the simulated person's answers computed from stale reads
    When each answer is appended only where the log check accepts it
    Then every request has at most one answer
    And every simulated answer is to a request that allows simulated people
    And the log checks clean

  Scenario: B083.14 A pause asked for just before the orchestrator stops holds
    Given a person job the orchestrator started
    And a person asked to pause it
    When the orchestrator stops before it reaps the pause, recording the job interrupted
    Then the job is paused, not queued
    And it is not started again until it is resumed
