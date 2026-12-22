Feature: A town run resumes from its own log
  Every input the engine cannot compute is recorded before the events it causes, so replaying
  the engine over the recorded inputs rebuilds the world at any step. Design note 036.

  Scenario: B036.1 A log that disagrees with its replay does not resume
    Given a recorded synthetic day
    When one of its engine events is altered and the day is resumed
    Then nothing resumes and the problem names the altered event's seq

  Scenario: B036.2 A stopped and resumed day equals an uninterrupted one
    Given a recorded synthetic day
    When the same day is stopped at several steps and resumed each time until its end
    Then its events equal the uninterrupted day's

  Scenario: B036.3 A step cut off mid-write is completed
    Given a recorded synthetic day cut off in the middle of a step
    When it is resumed
    Then exactly the step's missing events are returned to append
    And the log with them checks clean

  Scenario: B036.4 A case whose outcome was never recorded runs again
    Given a recorded synthetic day cut off after a case started and before its outcome
    When it is resumed
    Then that case's run is requested again

  Scenario: B036.5 A finished day needs nothing
    Given a recorded synthetic day that ended
    When it is resumed
    Then the day is reported ended with nothing to append and nothing to request
