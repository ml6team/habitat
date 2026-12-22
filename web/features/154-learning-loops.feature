Feature: What the pages say of better learning loops (design note 154)
  The Experiment page says when the workspace changed under a running experiment, which
  baseline version its loops kept; transfer as two checkpoints; "more right" apart from "as
  right and faster"; and the final checkpoint by its name.

  Scenario: B154.13 the baseline condition says when its loops kept it after the rollout changed
    Given an experiment whose loops kept version 3 after the rollout changed
    When the Experiment page is drawn
    Then the baseline condition says the rollout changed and its loops keep version 3
    And an experiment whose workspace did not change says nothing of it

  Scenario: B154.2 the headline names both checkpoints
    Given an experiment with a starting and a final checkpoint
    When the Experiment page is drawn
    Then its headline says the final checkpoint's count on other journeys against the starting one's

  Scenario: B154.2 a final checkpoint with no starting one says transfer was not measured
    Given an experiment with a final checkpoint and no starting one
    When the Experiment page is drawn
    Then its headline says transfer to other journeys was not measured

  Scenario: B154.18 the final checkpoint is named, has no verdict and is not a learning loop
    Given an experiment whose last run recorded the chain's stop
    When the Experiment page is drawn
    Then that row is "The final checkpoint" with the starting and final checkpoints' marks and no verdict chip
    And the sub-line does not count it as a learning loop

  Scenario: B154.9 the headline counts "more right" apart from "as right and faster"
    Given an experiment that adopted changes by both rules
    When the Experiment page is drawn
    Then its headline says how many made an agent more right and how many made one as right and faster
    And it never says "It learned" when no change made an agent more right

  Scenario: B154.3 a run of the processes played three times reads as a range
    Given an experiment whose runs of the processes were played three times
    When the Experiment page is drawn
    Then each row of marks says its range, "4 to 5 of 7 steps"
    And the chart plots each run's median

  Scenario: B154.4 overlapping ranges are never "up from"
    Given a final range that overlaps the baseline condition's
    When the Experiment page is drawn
    Then the headline says the counts are within the range of their plays, not "up from"
