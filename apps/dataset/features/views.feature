Feature: The contract's views show one partition each
  `analysis` shows the learning partition and `analysis_held_out` the held-out one; a task
  with no partition row is in neither. Design note 159 §2 and §2a.

  @docker
  Scenario: B159.29 The schema files make the harness's tables and the contract's views
    Given an environment's database with the schema files applied
    Then "harness" holds the tables scope, partitions, interactions, experiment_runs, moves, records and memory, and the view memory_current
    And "analysis" and "analysis_held_out" each hold the views cases, steps, spans, outcomes, organisation, changes and interactions
    And "harness.scope" is empty

  @docker
  Scenario: B159.24 A held-out or unassigned task has no row in an analysis view
    Given a record with one graded episode each on a learning task, a held-out task and a task with no partition
    And each episode's spans and indexed interactions
    Then "analysis" shows the cases, steps, spans, outcomes and interactions of the learning task only
    And "analysis_held_out" shows those of the held-out task only
    And the unassigned task's rows are in neither

  @docker
  Scenario: B159.24 A case whose steps are in two partitions has no case row, and each step is read in its own
    Given a record with a case of two steps, one on a learning task and one on a held-out task
    Then neither schema's "cases" shows the case
    And "analysis" shows its learning step only

  @docker
  Scenario: B159.24 The reading servers return nothing of a held-out or unassigned task
    Given a record with one graded episode each on a learning task, a held-out task and a task with no partition
    And each episode's spans and indexed interactions
    When every tool of the interactions and traces servers is asked without a filter
    Then every answer names the learning task's episode and neither of the other two

  @docker
  Scenario: B159.24 A persona's variant of a held-out task is held out with it
    Given a record with a graded episode on the task "t-held~p123", a persona's variant of a held-out task
    Then no "analysis" view shows a row of that episode
    And "analysis_held_out" shows its step, its case, its spans and its outcome
