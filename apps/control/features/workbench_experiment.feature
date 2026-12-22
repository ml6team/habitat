Feature: An experiment is served as one projection
  Control serves the experiments of the record and everything the Experiment page shows of
  one: its learning loops with the cases their records hold, the baseline condition, and a
  headline that says "learned" only when a change was adopted and more steps end right.
  Design note 150 §6.

  Scenario: B150.11 A name that is no experiment is refused
    Given the recorded experiment with four learning loops
    When an experiment that is not on record is asked
    Then the answer is 404

  Scenario: B150.37 With none named, the experiment shown holds an episode and changed last
    Given the recorded experiment and a newer experiment whose run holds no episode
    When the experiments are asked
    Then both are listed, the newer first
    And the default is the recorded experiment, with its four loops

  Scenario: B151.14 An experiment whose spec gives no title is named in words
    Given the recorded experiment and a newer experiment whose run holds no episode
    When the experiments are asked
    Then each title is the experiment's name with its words spaced and the first capitalised

  Scenario: B150.38 The loops are in order and each row's marks equal its runs of the processes
    Given the recorded experiment with four learning loops
    When the experiment is asked
    Then its loops are numbered 4 to 1, newest first
    And each loop's marks equal the visits its runs of the processes recorded
    And a loop that adopted has the old way and the new way over the same cases, step for step
    And the loop that adopted nothing has one row, the cases as it found them
    And no learning loop's marks say fresh
    And the chart's points equal the baseline condition's and each loop's standing counts
    And the last row is the baseline condition, with its processes by title

  Scenario: B150.18 A loop's first run of the processes addresses each case by the run that played it
    Given the recorded experiment with four learning loops
    When the experiment is asked
    Then every case of a loop's old way names the run before it
    And each such case opens from that run

  Scenario: B150.38 Learned is true only when a change was adopted and more steps end right
    Given the recorded experiment with four learning loops
    When the experiment is asked
    Then it adopted changes, as many steps end right now as at the baseline condition, and it does not say learned
    Given the same experiment as it stood after its first learning loop
    When that experiment is folded
    Then more steps end right than at the baseline condition and it says learned
    Given the same experiment with no learning loop that adopted
    When that experiment is folded
    Then it adopted nothing and does not say learned

  Scenario: B150.38 A verdict carries the screen that decided it, and says when the marks disagree
    Given the recorded experiment with four learning loops
    When the experiment is asked
    Then each loop's reason counts the asks at its failure points, right before and right after
    And the loop whose adopted changes left fewer steps right says the marks disagree
    And a loop recorded before adopters were named has none

  Scenario: B150.38 Only a proof run's marks say fresh
    Given the recorded experiment and a proof run of it
    When the experiment is asked
    Then the proof run has a row with the old way and the new way over its held-out cases
    And its marks say fresh, and its verdict is graduated

  Scenario: B150.39 An outcome not verified is counted as right nowhere
    Given a run of the processes in which one visit could not be graded
    When its marks are made
    Then the visit is not verified, its case is not right, and neither count of right includes it

  Scenario: B147.2 No sentence of the experiment names a run, a digest, a profile or a layer
    Given the recorded experiment with four learning loops
    When the experiment is asked
    Then no sentence or title in the answer holds a run's name, a digest, the profile's name or a layer's id
    And its honesty says replay, with no label
