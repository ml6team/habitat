@docker
Feature: A database per environment
  An environment's record lives in a database of its own, with roles of its own, and the
  database says which workspace and environment it belongs to. db-init creates them from the
  workspace's environments; control refuses a database that is another's. Design note 159 §2a.

  Scenario: B159.20 A role of one environment cannot connect to another environment's databases
    Given db-init has prepared the environments "night" and "other"
    When each role of "night" connects to the record and the sealed database of "other"
    Then the database refuses every connection

  Scenario: B159.20 The reading role selects from the analysis views and from nothing else, and writes nothing
    When the reader of "night" selects from an analysis view, from a record table and from a harness table, and inserts an interaction
    Then only the analysis view answers

  Scenario: B159.20 The measuring role cannot write, and no role changes an interaction or a memory
    When the measurer of "night" inserts a partition
    And control, the tracker and the measurer each try to update and delete in "harness.interactions" and "harness.memory"
    Then the database refuses each for lack of privilege

  Scenario: B159.21 db-init stops at an environment id that makes no valid database name
    When db-init is run for the environments "night Bad_Id"
    Then it stops, naming "Bad_Id"
    And no database of that environment exists

  Scenario: B159.21 db-init stops at a database whose scope names another workspace
    When db-init is run for the environment "night" of the workspace "elsewhere"
    Then it stops, naming the scope the database holds

  Scenario: B159.22 Control refuses a database whose scope names another environment
    Given control is told it serves the environment "other-one"
    When control builds its stores on the Postgres store
    Then it refuses, naming the scope the database holds and the one it serves

  Scenario: B159.22 Control refuses to start without its workspace and environment
    Given control is told no environment
    When control builds its stores on the Postgres store
    Then it refuses, naming the two settings it needs

  Scenario: B159.28 db-init creates an environment's databases, roles and scope once
    Given db-init has prepared the environments "night" and "other"
    Then "other" has a record database and a sealed database, six roles and its scope row
    When db-init is run for the environments "night other"
    Then it applies nothing and changes nothing

  Scenario: B159.28 The one database of before becomes the first environment's as it stands
    Given a server with a database "habitat" that holds a run, and its role "habitat_control"
    When db-init is run on it for the environment "first"
    Then the database is "habitat_first", it holds the run and the scope of "first"
    And the role "habitat_control" can no longer log in and "habitat_first_control" reads the run
