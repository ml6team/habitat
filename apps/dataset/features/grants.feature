Feature: What each role may do in an environment's database
  The reader selects from `analysis` and nothing else; the measurer reads and writes
  nothing; the index and the memory banks are append-only. Design note 159 §2a.

  @docker
  Scenario: B159.20 The reader can select from analysis and from nothing else, and can write nothing
    Given an environment's database with the schema files applied
    Then the "reader" can select from every view of "analysis"
    And the "reader" is refused a select from "analysis_held_out.cases"
    And the "reader" is refused a select from "record.episodes"
    And the "reader" is refused a select from "harness.interactions"
    And the "reader" is refused a select from "harness.partitions"
    And the "reader" is refused an insert into "harness.memory"

  @docker
  Scenario: B159.20 The measurer reads both partitions and cannot write
    Given an environment's database with the schema files applied
    Then the "measurer" can select from every view of "analysis_held_out"
    And the "measurer" can select from "record.episodes"
    And the "measurer" is refused an insert into "harness.memory"
    And the "measurer" is refused an insert into "harness.partitions"
    And the "measurer" is refused a delete from "record.cases"

  @docker
  Scenario: B159.20 No role can update or delete in the index or the memory banks
    Given an environment's database with the schema files applied
    And an interaction and a memory entry written by the tracker
    Then the "control" is refused an update and a delete in "harness.interactions"
    And the "control" is refused an update and a delete in "harness.memory"
    And the "tracker" is refused an update and a delete in "harness.interactions"
    And the "tracker" is refused an update and a delete in "harness.memory"
    And the "reader" is refused an update and a delete in "harness.memory"
    And the "measurer" is refused an update and a delete in "harness.interactions"

  @docker
  Scenario: B159.20 The tracker appends, and reads the current entries and what a report measures
    Given an environment's database with the schema files applied
    And an interaction and a memory entry written by the tracker
    Then the "tracker" can select from "harness.memory_current"
    # B159.71: the views the `memory` server's report measures on (007_memory_grants.sql).
    And the "tracker" can select from "analysis.cases"
    And the "tracker" can select from "analysis_held_out.steps"
    And the "tracker" is refused a select from "harness.memory"
    And the "tracker" is refused a select from "analysis.outcomes"
    And the "tracker" is refused a select from "analysis.organisation"
    And the "tracker" is refused a select from "analysis_held_out.changes"
    And the "tracker" is refused a select from "harness.partitions"
    And the "tracker" is refused a delete from "record.cases"
    And the "control" can select from "analysis_held_out.cases"
    And the "control" is refused moving a partition
