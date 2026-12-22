Feature: Identity in the record: a case, a step, and the runs of an experiment
  One definition and one key each, read from a log by pure rules, so a recorded log without
  the new fields reads the same as one played from now on. Design note 150 §1 and §9.

  Scenario: B150.16 A recorded log's episodes get a case by rule, and a journey's visits share one
    Given the recorded log of a learning loop that played three journeys after an adoption
    When its episodes' cases are read
    Then every episode has a case and a step
    And the visits of one journey share a case named by the journey's id and its start's sequence number
    And their steps count from 0 in the order they started
    And an episode of no journey is its own case at step 0

  Scenario: B150.16 A journey played twice in a run is two cases
    Given a log in which the same journey is started twice, each with two visits
    When its episodes' cases are read
    Then there are two cases, each with two steps

  Scenario: B150.15 An episode that names its case keeps it
    Given a log with an episode whose start names the case "floor-case-7"
    When its episodes' cases are read
    Then that episode's case is "floor-case-7"

  Scenario: B150.18 The runs of an experiment are its baseline condition and its loops in order
    Given the recorded logs of a baseline condition and four learning loops, and a dev run
    When the experiments' runs are read
    Then the experiment has the baseline condition at position 0 and loops 1 to 4 in order
    And the dev run belongs to no experiment

  Scenario: Note 150 §9 A recorded log still verifies, and the new fields change no recorded hash
    Given the recorded log of a learning loop that played three journeys after an adoption
    When every envelope is read and its hash recomputed
    Then every hash equals the recorded one
    And every envelope written back is the recorded line, byte for byte

  Scenario: Note 150 §9 The new fields are recorded when set
    When a loop's end names its adopter, a journey and an episode a title, and a grade its located failure
    Then each is on its envelope, and an envelope without them has none of the keys

  Scenario: B150.37 An empty run is never followed while another holds an episode
    Given the runs, newest first: an empty running run, an empty experiment run, a dev run with an episode and an experiment run with an episode
    Then the followed run is the experiment run with an episode
    Given the runs, newest first: an empty running run and an empty experiment run
    Then the followed run is the empty running run
    Given the runs, newest first: a dev run with an episode and a running run with an episode
    Then the followed run is the running run with an episode
    Given no runs
    Then no run is followed
