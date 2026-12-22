Feature: Principle 3 measures how much simulated customers overstate success
  People play customers in the terminal and on the live floor. The calibration compares
  their episodes with simulated ones per department, paired per task, and says what to
  collect when people have not played yet. Design note 058.

  Scenario: B058.1 Without human-played episodes nothing is claimed and the report says what to collect
    Given 4 simulated retail episodes on 2 tasks, 3 passing
    When the calibration is reported with at least 5 human episodes per department
    Then the retail row has 0 human episodes and no human rate
    And the retail row claims no gap
    And the advice names retail, 5 episodes and both ways to play

  Scenario: B058.2 A calibration spec with an unknown field is refused
    When a calibration spec with the field "arms" is loaded
    Then it is refused naming "arms"
    When a calibration spec naming the department "insurance" is loaded for the reference departments
    Then it is refused naming "departments"

  Scenario: B058.3 Episodes whose counterpart nothing records are left out and counted
    Given 2 graded retail episodes with no visit and no archive
    When the played episodes are folded
    Then none is simulated or human
    And 2 are counted as unknown

  Scenario: B058.4 A visit or a human archive makes an episode human-played
    Given a graded retail episode started with a visit
    And a graded retail episode whose archive says "human"
    And a graded retail episode whose archive says "simulator"
    When the played episodes are folded
    Then 2 are human-played and 1 simulated

  Scenario: B058.5 Rates with Beta intervals and the gap paired per task
    Given simulated retail episodes: task r-1 passes 2 of 2, task r-2 passes 1 of 2, task r-3 passes 2 of 2
    And human retail episodes: task r-1 passes 1 of 2, task r-2 passes 0 of 1
    When the calibration is reported
    Then the retail simulated rate is 5 of 6 with the Beta interval at 0.95
    And the retail human rate is 1 of 3 with the Beta interval at 0.95
    And the retail gap is 0.5 over 2 paired tasks with the gate's paired interval

  Scenario: B058.6 Determinism counts tamper and ungradable episodes, which no rate includes
    Given 3 simulated retail episodes graded pass, fail and tamper
    When the calibration is reported
    Then determinism is 2 of 3
    And the retail simulated rate is 1 of 2
