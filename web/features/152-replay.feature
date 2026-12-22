Feature: Replaying an experiment on the map: the transport and the timeline (design note 152)
  On a laptop, /map replays the experiment shown in the top bar: its baseline condition, its
  learning loops and its final checkpoint on one timeline. Under the sentence: restart, previous,
  play or pause, next, the speed and where it is in words; then a bar across the experiment with
  a segment per run, as wide as its wall time, and its marks. /stage is unchanged.

  Scenario: B152.1 the transport and the timeline only read
    Given the map of an experiment
    When restart, previous, play, pause, next, each speed and a seek on the bar are used
    Then the page has sent only GET requests

  Scenario: B152.2 the room's map has no transport and no timeline
    Given /stage
    Then no transport and no timeline is drawn

  Scenario: B152.3 no run id, event count or digest on the transport or the timeline
    Given the map of an experiment at any point of its timeline
    Then neither the transport nor the timeline shows a run id, an event count or a digest

  Scenario: B152.4 a segment per run, in order, each loop with its verdict
    Given an experiment of a baseline condition and four learning loops
    When its map is opened
    Then the timeline shows five segments: "Baseline", then "Loop 1" to "Loop 4"
    And each loop's segment carries its verdict: adopted, no better or not settled
    And each segment is as wide as its run's wall time, at least 48 px
    Given a run that recorded the chain's stop
    Then its segment is named "Final checkpoint" and carries no verdict

  Scenario: B152.5 speed divides the time, and a mark holds its readable length at 1x
    Given a replay playing at 1x
    Then each mark holds at least 4 seconds and a second per three words of its sentence
    When the speed is set to 2x, 4x or 8x
    Then the replay advances that many times faster

  Scenario: B152.6 a seek is a cut and keeps playing
    Given a replay playing
    When a point of the bar is clicked
    Then the map shows the state at the last event at or before that point, without walking
    And the replay keeps playing from there

  Scenario: B152.7 a live map scrubbed back stops following until Go live
    Given the map of a running experiment, following its head
    When the bar is clicked further back
    Then it stops following and says how many minutes behind it is
    When "Go live" is pressed
    Then it is at the head and follows again

  Scenario: B152.8 play goes through the baseline condition and each loop in order
    Given a replay at the start of the baseline condition
    When it plays
    Then it plays the baseline condition, then each learning loop in order
    And the transport names the segment, the step it is in and its minutes, in words

  Scenario: B152.9 restart goes back to the start, playing or paused as it was
    Given a replay paused in a learning loop
    When restart is pressed
    Then the playhead is at the start of the baseline condition, paused
    Given a replay playing
    When restart is pressed
    Then the playhead is at the start of the baseline condition, playing

  Scenario: B152.10 previous, next and the arrow keys step the marks
    Given a replay at a mark
    When next or the right arrow is pressed
    Then the playhead is at the next mark, and its sentence is the band's
    When previous or the left arrow is pressed
    Then the playhead is back at the mark before
    And an arrow with a modifier held, or with focus in a list, does nothing

  Scenario: B152.11 the map opens at the experiment's end, or following its head
    Given a finished experiment
    When its map opens
    Then it stands at the end of its last run, paused
    Given a running experiment
    When its map opens
    Then it stands at the head, following

  Scenario: B152.12 a replay of one run keeps its row of moments
    Given a replay of one run, with no experiment
    When its map opens
    Then it shows note 146's row of moments and no timeline
