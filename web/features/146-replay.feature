Feature: Live and replay are the same view; a replay has key moments (design note 146 §6)
  A replay plays the log through the same functions as the live map. It stops at key moments,
  each with a plain name and one sentence, and runs fast between them. For a room the same view
  plays with no control.

  Scenario: B146.1 a replay only reads
    Given a replay
    When every control of the map is used
    Then the page sends only GET requests
    And it offers no action on a waiting request

  Scenario: B146.2 no internals on the map
    Given any run
    When the map is shown, at every key moment
    Then no run id, event count, profile name, digest or layer id appears on it

  Scenario: B146.3 the honesty label stays on screen
    Given a sample or synthetic run
    When the map is shown, live or for a room
    Then its honesty label is on screen in words for the whole replay

  Scenario: B146.5 a run that ended no better or not settled plays to that verdict
    Given a run that ended no better, or not settled
    When its replay plays
    Then its last key moment is the verdict, in words: "no better" or "not settled"
    And the board shows both rows as they ended

  Scenario: B146.19 a replay stops at each key moment
    Given a replay
    When it plays
    Then it stops at each key moment long enough to read its sentence: at least 4 seconds, 1 second per 3 words
    And between two moments it runs fast, applying the log's events in order
    And the camera is where that moment happens: the lab for a trial, the person's desk for a decision
    And the sentence changes only at a moment
    And the same log and length give the same position at the same second

  Scenario: The key moments have plain names
    Given a run with a baseline, a studied failure, a change, a trial, a verdict and a decision
    Then its moments are named: the baseline, a case fails, a change is written, active lab, the verdict, <person> decides
    And a run without one of them has no such moment

  Scenario: B146.20 for a room: no control, no top bar, no small text, the same frames
    Given /stage at 1920 by 1080
    When a replay plays
    Then no control and no top bar is drawn
    And no text is under 28 px, except name tags, signs and station names
    And the same log, length and second give the same frame
