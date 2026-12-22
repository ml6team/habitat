Feature: Control names every episode's case, sends its trace and writes its root span
  An episode is one OpenTelemetry trace: control mints it, every call of the episode is sent
  inside it with the run, the case and the episode, and control writes the root span when the
  episode ends. The store is chosen by one setting, and the store chosen is the only place the
  run lives: on the Postgres store nothing of the run's log, archives or artefacts is a file.
  Design note 150 §1, §4, §8 and §9, and its amendment of 20 Nov 2026.

  Background:
    Given the reference workspace with fake services

  Scenario: B150.12 A sealed task is not played, so nothing of a trace is sent for it
    When "ava" is asked to run an episode on a sealed retail task
    Then the episode is refused before any session opens
    And no rollout request and no session carries a run, case, episode or trace context header
    And the trace record holds no span

  Scenario: B150.7 A record that cannot be reached when the run starts refuses the episode
    Given the Postgres store is chosen and its database cannot be reached
    When "ava" runs an open episode on retail task "1"
    Then the episode is refused with the reason, before any session opens
    And nothing is written to the data directory

  Scenario: B150.49 A store lost after it was opened fails the next episode, and nothing is written in its place
    Given the store cannot be reached from now on
    When "ava" is asked to run an open episode on retail task "1"
    Then the episode fails, saying the store cannot be reached
    And nothing is written to the data directory

  # B150.15 as written (the start names its case in its `case` field) is not built: the log's
  # own checks read that field as a floor case, which may start once in a department, so a
  # retried visit would be refused (see the backend track's findings). The case every reader
  # gets by the log's rule is the one control sends and records everywhere else.

  Scenario: B150.15 A lone episode is its own case, by the log's rule
    When "ava" runs an open episode on retail task "1" named "ep-1"
    Then by the log's rule its case is "ep-1", and its start carries the department's title
    And its start carries no case field, which the log's checks keep for the floor

  Scenario: B150.15 A journey's visits are steps of the journey's case, by the log's rule
    When a journey is played twice in one run
    Then by the log's rule every visit's case is its journey's id with the sequence number of that journey's start
    And the two plays are two cases with their visits as steps 0 and 1
    And every visit's calls were sent with that case

  Scenario: B150.20 Every model endpoint and the tool client of an open episode are given the four headers
    When "ava" runs an open episode on retail task "1" named "ep-1"
    Then every model endpoint the rollout received sends the run, the case "ep-1", the episode "ep-1" and the episode's trace context, beside the meter's tag
    And the rollout's request names the trace for its tool client
    And the customer's endpoint the session opened with sends the same four headers
    And no endpoint carries the sealed header

  Scenario: B150.21 When an episode ends, its root span is in the trace record
    When "ava" runs an open episode on retail task "1" named "ep-1"
    Then the trace record holds one root span for the episode, with the computed ids and no parent
    And its start and end are the times of the episode's start and completion events
    And it names the run, the case, the episode, the agent and the department
    And a call the gateway records with the episode's trace context is its child

  Scenario: B150.21 B150.25 On the file store no database is asked, no root span is written, and the episode plays as before
    Given the file store is chosen, and a database it names cannot be reached
    When "ava" runs an open episode on retail task "1" named "ep-1"
    Then the episode is graded and its log holds its start, grade and completion
    And the run's log is the data directory's file

  Scenario: Note 150 §9 A grade records where the grader located the failure
    Given the grader locates the failure of retail task "1" at action 3, a wrong write with "modify_order"
    When "ava" runs an open episode on retail task "1" named "ep-1"
    Then the grade's located failure is that kind, tool and action

  Scenario: B150.50 A run played on the store leaves nothing of it under the data directory
    When a journey is played twice in one run
    Then the data directory holds no run's log, no archives and no artefacts
    And the store holds the run's log, which verifies, the visits' archives and the artefacts their starts name

  Scenario: B150.27 A run played on the store exports the same log as one played on the file store
    When a journey is played on the file store and again on the store, with the same seeds and clock
    Then the two runs' exported logs are equal byte for byte

  Scenario: B150.20 The gateway's tracing policy records the run, the case and the episode
    Then the gateway's trace attributes read "habitat.run", "habitat.case" and "habitat.episode" from the three headers
    And they stand beside the sealed mark and the meter's tag in the rendered tracing policy
