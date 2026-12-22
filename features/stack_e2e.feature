Feature: The stack end to end: a layers run that survives a restart, and a gate a person job answers
  Replaces the autopilot's end-to-end check (`make stack-e2e`, notes 072 and 073). The stack
  runs on the `test` profile with the library desk and the scripted model, so no hosted model
  is called. Design note 121.

  @docker
  Scenario: B121.6 A layers run survives a restart mid-round
    Given the stack on the "test" profile with the library desk
    When a layers experiment with a prompt and a harness layer is submitted as a job
    And control is restarted while a step's round is running
    Then the lab job resumes and finishes
    And the run holds each proposal, evaluation and step once
    And the meter's total for the run equals the sum of its steps

  @docker
  Scenario: B121.6 A gate run by hand is answered by the person job
    Given the stack on the "test" profile with the library desk and a person job on
    When a person runs a context gate in supervised mode on a candidate the layers run proposed
    Then the person job answered the gate's request
    And the job list says no gate waits for a person
