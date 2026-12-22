Feature: The page follows a running experiment and shows its conversations as they happen
  The stack's page follows the experiment run that changed last, knows whether its writer is
  still running, and serves an episode's turns while it plays: from the env session, then from
  its archive once graded. Sealed episodes stay in the grader; the page only sees that a
  sealed measurement is running. Design note 128.

  Scenario: B128.1 An episode that is not in the followed run is refused
    Given a running experiment run with an open episode in session "s-1"
    When the turns of episode "nobody" are asked for
    Then the answer is 404
    And a write to the open episode's turns is 405

  Scenario: B128.2 An open episode recorded without a session has no turns yet
    Given a running experiment run with an open episode recorded without a session
    When the turns of the open episode after 0 are asked for
    Then there are no turns and the episode has not ended

  Scenario: B128.3 An open episode's turns are its env session's
    Given a running experiment run with an open episode in session "s-1"
    And the env holds 3 turns for session "s-1"
    When the turns of the open episode after 1 are asked for
    Then they are the env's turns from 1, asked of session "s-1"
    And the episode has not ended

  Scenario: B128.4 A graded episode's turns are its archive's
    Given a running experiment run with a graded episode and its archive
    When the turns of the graded episode after 1 are asked for
    Then they are the archive's transcript from 1, ended, with its outcome and trajectory

  Scenario: B128.5 An open episode in a run that stopped was interrupted
    Given a stopped experiment run with an open episode in session "s-1"
    And the env holds 3 turns for session "s-1"
    When the turns of the open episode after 0 are asked for
    Then there are no turns, the episode has ended and it has no outcome

  Scenario: B128.6 An episode's start names its env session
    When an episode's opening events are made for session "s-9"
    Then its EpisodeStarted names session "s-9"
    And an EpisodeStarted without a session serialises without the field

  Scenario: B128.7 The page follows the running run, else the experiment that changed last
    Given runs "exp-a-layers-s0", "exp-b-comparison-s0" and "dev-workstation-1" written in that order
    Then the followed run is "exp-b-comparison-s0"
    And the run cards mark "exp-b-comparison-s0" as on screen
    When "exp-a-layers-s0" is written by this process
    Then the followed run is "exp-a-layers-s0"
    Given runs "dev-workstation-1" and "baseline-shop-v1" written in that order
    Then the followed run is "baseline-shop-v1"

  Scenario: B128.8 A run is running while its writer is alive
    Given a run whose writer is this process
    Then the run is running and the page says so
    Given a run whose writer has exited
    Then the run is not running and the page says so
    Given a run with no writer file
    Then the run is not running and the page says so

  Scenario: B128.9 A sealed measurement is recorded around the grader's call
    When control asks the grader for sealed evidence and the grader answers
    Then the run records the measurement started on the agent's departments, then ended "measured"
    When control asks the grader for sealed evidence and the grader fails
    Then the call raises and the run records the measurement ended "failed"

  Scenario: B128.10 The followed log is loaded again only when it changed
    Given a followed run's log read once
    When it is read again unchanged
    Then it was not loaded again
    When one more event is appended and it is read again
    Then the read has the new event
