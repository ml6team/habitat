Feature: Control records the canary's uses as alarms for a person
  Control sweeps the grader's canary uses into the workspace's run as on-the-loop requests
  on the alarms route, once per use, and a real person acknowledges them. Design note 078.

  Background:
    Given a workspace run
    And a grader whose trace store holds 2 canary uses in the gateway's access-log format

  Scenario: B078.4 A second sweep raises nothing new
    Given control swept the alarms once
    When control sweeps the alarms again
    Then the workspace run still holds 2 alarm requests

  Scenario: B078.4 A sweep with nothing to raise writes nothing, not even a new run
    Given a grader whose trace store holds no canary use
    When control sweeps a workspace whose run does not exist yet
    Then no run is written

  Scenario: B078.5 A simulated person cannot acknowledge an alarm
    Given control swept the alarms once
    When a simulated person tries to acknowledge the first alarm
    Then it is refused and nothing is recorded

  Scenario: B078.6 A sweep records one request per canary use
    When control sweeps the alarms
    Then the workspace run holds 2 alarm requests raised by the system, for a real person only
    And the log checks clean
    And habitat alarms list shows both as open

  Scenario: B078.7 A person acknowledges an alarm
    Given control swept the alarms once
    When the operator acknowledges the first alarm with habitat alarms ack
    Then the workspace run records the acknowledgement by a person
    And habitat alarms list shows one open alarm

  Scenario: B076.4 Rendering the gateway's configuration needs the tool lock
    Given a workspace without a tool lock
    When habitat gateway render runs
    Then it refuses and says to run habitat tools lock

  Scenario: B078.3 Rendering takes the canary from a file
    Given a key canary in a file
    When habitat gateway render runs with the canary file
    Then the configuration holds the canary's hash and never its value
