Feature: Experiment: did it learn (design note 147 §2)
  One sentence from the log, a small chart beside it, the learning loops newest first, the
  baseline condition last, and what changed for people.

  Scenario: B147.6 the headline never says "it learned" when it did not
    Given a run in which no change was adopted
    When Experiment is shown
    Then its headline says so and does not say "it learned"
    And a learning loop that ended no better or not settled has the same row as an adopted one, with that verdict in words
    Given a run in which a change was adopted and no more cases end right than at the baseline condition
    Then the headline names both counts and does not say "it learned"

  Scenario: B147.4 a sealed measurement appears as counts only
    Given a run with a sealed measurement
    When any workbench page is shown
    Then the measurement appears as counts only
    And it lists no case and links to no case or trace
    And no page shows a message or an action of a sealed case

  Scenario: B147.10 the learning loops, newest first, the baseline condition last
    Given a run with learning loops
    When Experiment is shown
    Then they are listed newest first and named "Learning loop n"
    And each row's marks and counts equal the log's for that loop
    And the chart's points equal the rows' counts
    And no two of the chart's labels overlap, whatever the number of loops
    And the last row is the baseline condition
    And a learning loop that adopted a change has two rows over the same cases, labelled as played again
    And one that adopted nothing has one row
    And only a proof run's rows are labelled fresh
    And each verdict carries the measurement that decided it

  Scenario: B147.11 what changed for people
    Given two verification maps of a run
    When Experiment is shown
    Then "What changed for people" names where a person is asked now against the baseline condition, with both counts
    Given one map or none
    Then the panel is absent
