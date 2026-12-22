Feature: Requests are raised once, and episode rows name their own start, under parallel episodes
  Parallel episodes each raise what is due when they finish (design note 061); the fold and
  its appends happen under the run's lock, so concurrent writers raise each request once.
  Control's episode and trajectory rows pair each grade with its own start. Design note 085.

  Scenario: B085.2 Eight writers raising at the same moment append each due request once
    Given a run's log where 3 handed-off episodes have no request yet
    When 8 writers raise what is due at the same moment, each having read the log first
    Then 3 requests are appended, one on each episode
    And the log checks clean

  Scenario: B085.2 A writer that folds under the lock sees what the writer before it appended
    Given a run's log where 1 handed-off episode has no request yet
    And a writer folding what is due under the lock is held before it appends
    When a second writer raises what is due meanwhile
    Then the second writer folds only after the first appended
    And 1 request is appended

  Scenario: B085.5 The episode and trajectory rows of two parallel arms name their own context and start
    Given a gate's two arms on task "renew-first" by "robin", started as "gate-x-0" under context "sha256:incumbent" and "gate-x-1" under context "sha256:candidate", in parallel
    When control folds the episode rows and the trajectory rows
    Then the row of "gate-x-0" names context "sha256:incumbent" and its own start
    And the row of "gate-x-1" names context "sha256:candidate" and its own start
