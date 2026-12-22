Feature: The verification map's policy is validated and a recorded run's map is written
  `constitution/verification.yaml` is human-owned: a tolerance per risk class and, per
  department, each tool's decision kind and risk class. `habitat validate` refuses a tool of the
  tool lock with no risk class, naming it; a workspace without the file validates as before.
  `habitat verification map` reads a recorded run's log and its episodes' archives and writes
  `verification-map.json` and `verification-map.md` beside the log; the API serves the JSON.
  No learner reads the map or the policy. Design note 145 §3.

  @checkout
  Scenario: B145.19 A tool with no risk class stops validation, naming the tool
    Given a copy of the library desk workspace
    And its verification policy maps every tool but "waive_fee"
    When habitat validate runs on it
    Then it exits non-zero naming "verification.yaml" and "waive_fee"
    And the grader tests did not start

  @checkout
  Scenario: B145.19 A workspace without a verification policy validates as before
    Given a copy of the library desk workspace
    When habitat validate runs on it
    Then every stage passes
    And the verification stage says there is no verification.yaml

  Scenario: B145.19 The commerce demo's proposed policy maps every tool of its tool lock
    When the commerce demo's verification policy is checked
    Then it passes, naming how many tools it maps

  @checkout
  Scenario: B145.16 A recorded run's map is written beside its log
    Given a copy of the desk fixture run
    When habitat verification map runs on it with the commerce demo's workspace
    Then the run holds verification-map.json and verification-map.md
    And the JSON reads as the map of its 3 graded episodes at the gate's confidence
    And the telecom rows include a final reply that failed unlocated
    And every row's judge tier is not measured

  @checkout
  Scenario: B145.16 A workspace without a verification policy draws no map
    Given a copy of the desk fixture run
    When habitat verification map runs on it with the library desk's workspace
    Then it is refused naming "verification.yaml"
    And the run holds no verification-map.json

  @checkout
  Scenario: B145.21 The API serves a run's map, and nothing for a run without one
    Given a copy of the desk fixture run with its map written
    When the API is asked for the run's verification map
    Then it answers the written map
    And a run without a map answers 404

  @checkout
  Scenario: B145.20 The learn service mounts no workspace, so no learner reads the policy or a map
    When the compose file's learn service is read
    Then none of its volumes holds the workspace or the data volume's runs
