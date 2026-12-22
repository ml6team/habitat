Feature: The store HABITAT_STORE names is the only place a run lives
  "postgres should be the only place the data lives" (20 Nov 2026). On the Postgres
  store a run's log, its episodes' archives, the artefacts and the run's written-once reports
  are read and written only in Postgres, through the ports; nothing of them is a file. A run
  held by one writer is a lease, not a lock file. The setting defaults to `postgres`. What
  note 150 §8 moves in its steps 2 to 4 (the scheduler's log, the meter's records, round
  ledgers, the baselines log, lock files, the learner's and the grader's files) is not moved
  here. Design note 150 §3, §7 and §8, amendment of 20 Nov 2026.

  Scenario: B150.46 No module outside the file adapters opens a run's files
    Given the modules of control
    Then none outside the file adapters and the stores not yet moved builds a log, archive or artefact store from a path
    And none joins a run's directory to its log or its archives, or lists the data directory's runs

  Scenario: B150.47 A second writer cannot hold a run the first holds
    Given a run held by a first writer on the store
    When a second writer tries to hold it
    Then it is refused, naming that another writer holds it
    And the run reads as running

  Scenario: B150.47 A writer that stopped renewing loses its run when its lease lapses
    Given a run held by a first writer on the store, with a lease of a second
    When the first writer stops renewing and its lease lapses
    Then the run reads as not running
    And a second writer may hold it and append to its log, chained to the first's

  Scenario: B150.47 A writer that lets go of its run frees it at once
    Given a run held by a first writer on the store
    When the first writer lets go of it
    Then the run reads as not running
    And a second writer may hold it and append to its log, chained to the first's

  Scenario: B150.47 Holding and writing a run on the store writes nothing to the data directory
    Given a run held by a first writer on the store
    When the writer appends to its log, and an archive and an artefact are written
    Then the data directory holds nothing

  Scenario: B150.48 HABITAT_STORE names Postgres when it is not set
    Given an environment that does not set HABITAT_STORE
    Then the store chosen is "postgres"
    And a store it does not know is refused, naming the two it takes
