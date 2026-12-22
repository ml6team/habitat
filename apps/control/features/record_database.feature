@docker
Feature: The experiment record's database: its roles, its schema and what the tables keep
  One Postgres address per service and no service that may change a schema. A one-shot
  db-init creates the roles and databases and applies the versioned SQL files, each once.
  Immutable tables are immutable by grant. Design note 150 §2 and §3.

  Scenario: B150.6 Control's role cannot connect to the sealed zone's database
    When control's role connects to the database "habitat_night_sealed"
    Then the database refuses the connection

  Scenario: B150.6 Control's role cannot connect to the gateway's database
    When control's role connects to the database "habitat_gateway"
    Then the database refuses the connection

  Scenario Outline: B150.6 Control's role cannot update or delete a row of an immutable table
    Given a run with its log, an archive, an artefact, a span and a job event in the record
    When control's role tries to <change> a row of "<table>"
    Then the database refuses it for lack of privilege
    And the row is as it was

    Examples:
      | change | table      |
      | update | events     |
      | delete | events     |
      | update | archives   |
      | delete | archives   |
      | update | artefacts  |
      | delete | artefacts  |
      | update | spans      |
      | delete | spans      |
      | update | job_events |
      | delete | job_events |

  Scenario: B150.6 Control's role cannot change a table's definition
    When control's role tries to add a column to "events", drop "spans", create a table and drop the sealed constraint
    Then the database refuses each for lack of privilege

  Scenario: B150.3 The table refuses a sealed span inserted directly
    When a span that carries the sealed mark is inserted into the table directly, as control and as the administrator
    Then the table refuses both by its constraint "no_sealed_span"
    And the table holds no span

  Scenario: B150.7 Control refuses a database whose schema version is not the one it expects
    Given a database whose schema is one version ahead of this control
    When control builds its stores on the Postgres store
    Then it refuses, naming the version it found and the one it expects
    And nothing is written to the data directory

  Scenario: B150.7 Control refuses a database it cannot reach
    Given a database address nothing listens on
    When control builds its stores on the Postgres store
    Then it refuses, saying the database cannot be reached
    And nothing is written to the data directory

  Scenario: B150.7 Control refuses a database db-init has not prepared
    Given a database with no schema applied
    When control builds its stores on the Postgres store
    Then it refuses, naming the version it found and the one it expects

  Scenario: Note 150 §2 db-init applies each file once, in order, and records it
    Then the schema versions recorded are the files of db/record, in order
    And the version control expects is the newest file
    When db-init runs again
    Then it applies nothing and the versions are as they were

  Scenario: Note 150 §2 db-init refuses files that are out of order
    When db-init runs with a file numbered 005 after 003
    Then it fails, naming the file, and the versions are as they were

  Scenario: Note 150 §3 Spans have a partition for every month through 2028, and a default
    Then "spans" has a partition for each month from 2026-01 through 2028-12 and a default one
    And a span of November 2026 is stored in its month's partition
    And a span of 2031 is stored in the default partition

  Scenario: B150.8 Two appends to one run at once from two connections are both kept
    Given a run with 1 event in the record
    When 4 writers on connections of their own each append 25 events at once
    Then the log holds 101 envelopes in one order, each chained to the one before
    And the run's head is its last envelope

  Scenario: B150.9 A changed row is found by its line, its columns and the head
    Given a run with 3 events in the record
    When the administrator changes the hash column of its second row
    Then verifying the run names seq 1
    When the administrator restores it and moves the head back by one
    Then verifying the run says the head is not the log's last row

  Scenario: B150.30 The derived tables rebuilt equal what the appends wrote
    Given the recorded logs of a baseline condition and a learning loop appended to the record
    Then every episode's case and step are those the log's rule gives
    And a journey's visits share one case and each case has its steps from 0
    When the derived tables are emptied and rebuilt
    Then they equal what the appends wrote

  Scenario: B150.27 Appends to the Postgres store write the lines the file store writes
    Given a recorded log replayed event by event, with its actors and times, into the file store and into the Postgres store
    Then the two logs are equal byte for byte, and equal to the recorded lines
    And the Postgres store applies the log's checks: an episode whose task was never queued is refused

  Scenario: B150.26 Retention drops whole months older than keep_days
    Given spans of January 2026, of last month and of this month in the record
    And a workspace whose telemetry sets record.keep_days to 45
    When "habitat db retain" is run for the workspace
    Then every month that ended more than 45 days ago is dropped, January 2026's spans with it
    And the spans of last month and of this month are still in the record
    And a span of a dropped month that arrives later is still stored, in the default partition

  Scenario: B150.26 Without keep_days nothing is removed
    Given spans of January 2026, of last month and of this month in the record
    And a workspace whose telemetry sets no keep_days
    When "habitat db retain" is run for the workspace
    Then no partition is dropped and every span is still in the record

  Scenario: Note 150 §8 The commands work on the Postgres store
    Given a data volume with two runs
    When "habitat import" is run with the data volume on the Postgres store
    Then both runs are in the record and "habitat db verify" finds nothing
    When the administrator changes a row and "habitat db verify" is run again
    Then it exits 1, naming the broken run
    When the derived tables are emptied and "habitat db rebuild" is run
    Then the derived tables hold the runs' episodes again
