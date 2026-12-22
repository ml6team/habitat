Feature: Every graded episode can be found, traced and evaluated from the replay
  The Trajectories view lists graded episodes with the configuration they ran with, their
  timing, usage and counterpart; the trace links to Langfuse only when the workspace says
  where it is. Everything is read from the log and the run's archives. Design note 039.

  Scenario: B039.2 A Langfuse link with credentials in its URL is refused
    # A made-up user and password: the point is that the loader refuses them.
    # pragma: allowlist nextline secret
    Given a workspace whose telemetry links Langfuse at "http://operator:secret@localhost:3100"
    When the workspace is loaded
    Then it is refused naming "links.langfuse.url"

  Scenario: B039.3 Without a workspace there is no Langfuse link
    Given a run with one graded episode, served without a workspace
    When the telemetry links are requested
    Then there is no Langfuse link

  Scenario: B039.3 With a workspace that names Langfuse, the link is served
    Given a run with one graded episode, served with a workspace whose telemetry links Langfuse at "http://localhost:3100" project "habitat"
    When the telemetry links are requested
    Then the Langfuse link is "http://localhost:3100" with project "habitat"

  Scenario: B039.4 A missing archive leaves the log's facts
    Given a run with one graded episode whose archive was removed from the store
    When the trajectories are requested
    Then there is one row with the episode's outcome and context
    And the row has the usage the log recorded, and an unknown counterpart and harness

  Scenario: B039.10 A row carries the configuration, the duration, the usage and the counterpart
    Given a run with one graded episode, served without a workspace
    When the trajectories are requested
    Then the row's configuration names the episode's context
    And the row's duration is its grade's time minus its start's
    And the row's usage equals its archive's summary
    And the row's counterpart is "simulator"
