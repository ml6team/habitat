Feature: Baseline conditions in control: measured once, read by every experiment
  `habitat baseline` adopts versions for a person, measures a version's condition as its own
  job under its own budget, and every experiment reads the condition of its pinned version
  without ever writing one. The services are fakes; no model is called. Design note 119.

  Scenario: B119.2 An experiment without a covering condition refuses phase 2 and spends nothing
    Given the baseline "retail" at version 1 with no measured condition
    When a comparison run on it starts phase 2
    Then it refuses naming the missing tasks, their episodes and their estimated cost
    And nothing is played and no condition is created

  Scenario: B119.7 A condition job run twice, resumed or concurrently plays no item twice
    Given a condition job for version 1 of "retail" on 6 tasks
    When it is run, interrupted after 4 items, run again, and run once more at the same time as another request
    Then each of the 12 items was played once
    And the concurrent request joined the running job

  Scenario: B119.9 An infrastructure failure is retried and never counted; a failed task is never replayed
    Given a condition job whose rollout fails twice for the infrastructure on one task
    And a task the baseline fails
    When the job finishes
    Then the failed attempts are not items, the retried episode is
    And the failed task is not played again when the job runs again

  Scenario: B119.10 Two experiments on different days read the same condition
    Given a measured condition of version 1 of "retail" on the stub profile
    When two experiments a day apart run on it
    Then neither plays a condition episode
    And each report names the baseline, version 1, its content id, the fingerprint's changes, the waivers and the sentinel's drift estimate

  Scenario: B119.14 A workspace exported with its conditions is reused elsewhere without playing
    Given a measured condition in one stack's data
    When the workspace is exported with its conditions and imported into another data directory
    Then the condition's id, items and index are equal
    And an experiment there reuses it without playing

  Scenario: B119.16 A run pinned to version 1 finishes on it while a person adopts version 2
    Given a comparison run pinned to version 1 of "retail"
    When a person adopts version 2 while the run is going on
    Then the run finishes on version 1
    And its report says that version 2 exists

  Scenario: B119.15 A condition's spend is on the baseline's own account and budget
    Given a condition job for version 1 of "retail" under its own cap of 32 euros
    When it plays
    Then every call is tagged with the account "baseline-retail-v1"
    And its episodes are admitted against the baseline's cap only

  Scenario: B130.11 A scan records the code on the episode path, so a fix there is a new condition
    Given the env runtime and the rollout report the digests of their code
    When the workspace is scanned, and scanned again after the env runtime's code changed
    Then the two scans' behaviour ids differ
    And a scan of services that report no code records none and keeps its content id

  Scenario: B130.12 A scan records the agents' routes, so a change of their reasoning effort is a new condition
    Given the env runtime and the rollout report the digests of their code
    When the workspace is scanned, and scanned again after the agents' route on "workstation_fast" reasons at "none"
    Then the two scans' behaviour ids differ

  Scenario: B134.3 An experiment's first submission generates the baseline and measures it first
    Given the env runtime and the rollout report the digests of their code
    And no version of "retail" yet
    When an experiment naming "retail" with a budget of 5 euros is submitted
    Then version 1 of "retail" is recorded by the system as a generated new scan
    And a measure job for its condition is submitted with a budget of 5 euros

  Scenario: B134.4 A submission on an unchanged workspace with a complete condition records nothing
    Given the env runtime and the rollout report the digests of their code
    And no version of "retail" yet
    And an experiment naming "retail" with a budget of 5 euros was submitted and its condition measured
    When an experiment naming "retail" with a budget of 5 euros is submitted
    Then no version is recorded and no measure job is submitted

  Scenario: B134.5 A submission after a fix on the episode path generates the next version
    Given the env runtime and the rollout report the digests of their code
    And no version of "retail" yet
    And an experiment naming "retail" with a budget of 5 euros was submitted and its condition measured
    When the env runtime's code changes and the experiment is submitted again
    Then version 2 of "retail" is recorded by the system as a generated new scan naming its parent and its diff
    And a measure job for its condition is submitted with a budget of 5 euros

  Scenario: B134.6 Planning a submission records nothing
    Given the env runtime and the rollout report the digests of their code
    And no version of "retail" yet
    When the experiment's baseline is planned
    Then it names version 1 as what a submission would generate
    And no version is recorded

  Scenario: B137.9 and B137.4 A lineage measured as a panel plays its panel's items and learns nothing
    Given the lineage "retail" measured as a panel of 2 repeats on tasks "7" and "8" only
    When version 1 is adopted and its condition is measured
    Then tasks "7" and "8" were each played at seeds 0 and 1, once, and nothing else
    And the condition's run records episodes and seed artefacts only, nothing a learner made
