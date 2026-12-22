Feature: A new workspace starts small and is validated before anything runs
  `habitat init` writes a workspace on the example pack; `habitat validate` checks the
  manifests, then runs the grader tests, and passes only when the constitution's locks
  are drawn and agree with the graders. Design note 017.

  Scenario: B017.1 Init refuses a directory that is not empty
    Given a directory that holds a file
    When habitat init runs on it
    Then it is refused
    And nothing else is written

  @checkout
  Scenario: B017.2 A manifest problem stops validation before the grader tests
    Given a fresh workspace from habitat init
    And its organisation file names an unknown pack
    When habitat validate runs on it
    Then it exits non-zero
    And the grader tests did not start

  @checkout
  Scenario: B017.3 B017.4 A fresh workspace passes once its locks are drawn
    Given a fresh workspace from habitat init
    When habitat validate runs on it
    Then it exits non-zero naming the missing locks and the commands that draw them
    When its splits are drawn and its floor is locked
    And habitat validate runs on it
    Then every stage passes

  @checkout
  Scenario: B040.3 An envelope with an unknown layer fails validation before the grader tests
    Given a fresh workspace from habitat init
    And its envelope names the layer "weights"
    When habitat validate runs on it
    Then it exits non-zero naming "envelope.yaml" and "weights"
    And the grader tests did not start

  @checkout
  Scenario: B061.15 B059.9 A grader or sealed set not drafted by a person fails validation on origination
    Given a fresh workspace from habitat init
    And its people file records the grader "plugins/argument_repair" as drafted by a learner
    When habitat validate runs on it
    Then it exits non-zero naming "origination" and "plugins/argument_repair"
    And the grader tests did not start
