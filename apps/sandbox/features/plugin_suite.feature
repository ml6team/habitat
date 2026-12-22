Feature: A plugin's suite from the constitution judges the candidate from another process
  The suite runner reads the features people wrote, collects every hook input they need, has a
  child interpreter load the candidate and answer them, and judges the answers itself. The
  candidate never shares a process with its judge. Design note 052.

  Scenario: B052.3 A plugin with no suite is refused without running anything
    Given an empty suites directory
    And the seed plugin "argument_repair"
    When its suite runs
    Then the outcome is "refused" saying a person writes the suite first

  Scenario: B051.1 A candidate the rules refuse never reaches the child
    Given the library desk's suites
    And a candidate that imports subprocess
    When its suite runs
    Then the outcome is "refused" with a problem under the rule "import"
    And no case ran

  Scenario: B052.2 A candidate that invents a value fails the property that says so
    Given the library desk's suites
    And a candidate that fills a missing query with "unknown"
    When its suite runs
    Then the outcome is "failed"
    And the case "Repair never invents a value" failed with a counterexample

  Scenario: B052.2 A candidate that refuses repairable calls fails
    Given the library desk's suites
    And a candidate that refuses every call
    When its suite runs
    Then the outcome is "failed"
    And the case "Repair never refuses a call" failed with a counterexample

  Scenario: B052.4 A candidate that prints when it loads cannot answer for its judge
    Given the library desk's suites
    And a candidate that prints a passing report when it loads
    When its suite runs without the static check
    Then the outcome is "error"
    And no case passed

  Scenario: B052.4 A candidate that returns a report-shaped value fails its cases
    Given the library desk's suites
    And a candidate whose on_call returns a passing report
    When its suite runs
    Then the outcome is "failed"

  Scenario: B052.6 A candidate that never returns is killed and fails as a timeout
    Given the library desk's suites
    And a candidate whose on_call loops forever
    When its suite runs with a one second child limit
    Then the outcome is "timeout"

  Scenario: B052.7 The seed plugin passes every scenario and property of its suite
    Given the library desk's suites
    And the seed plugin "argument_repair"
    When its suite runs
    Then the outcome is "passed"
    And every case passed
    And the report names the suite's digest

  Scenario: Outline examples and result steps run as written
    Given a suite with an outline over two calls and a result scenario
    And a plugin whose on_call uppercases strings and whose on_result adds a note
    When its suite runs
    Then the outcome is "passed"
    And 3 cases ran

  @docker
  Scenario: B052.7 The seed plugin's suite passes under gVisor with the suite mounted read-only
    Given the library desk's suites
    And the seed plugin "argument_repair"
    When its suite runs under runsc
    Then the outcome is "passed"
    And the container no longer exists
