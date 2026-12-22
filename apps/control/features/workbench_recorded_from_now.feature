Feature: What the pages lacked is recorded when a learning loop ends
  From now on a loop's end names who adopted (the loop's rule, or a person's role), and
  where the workspace has a verification policy the run's verification map is stored through
  the reports. A case's title and a grade's located failure are written at play time; the
  projections read each where it is recorded, and an older run shows what it has.
  Design note 150 §9.

  Scenario: B150.42 A map that cannot be made does not undo a loop's end
    Given a learning loop that adopts a change, with an executor whose map cannot be made
    When the loop is played
    Then the loop's end is recorded, and the run says no verification map was made

  Scenario: B150.42 A workspace without a policy stores no map
    Given a recorded learning loop and a workspace with no verification policy
    When the loop's verification map is recorded
    Then nothing is stored, and the run has no verification map to serve

  Scenario: B150.42 A loop that adopts names the rule that adopted
    Given a learning loop in which a change for one agent helps a lot
    When the loop is played
    Then its end names the adopter as the rule called screen
    And the executor was asked to store the run's verification map, after the end was recorded
    Given a learning loop in which nothing any agent tries helps
    When the loop is played
    Then its end adopted nothing and names no adopter

  Scenario: B150.42 Where the workspace has a policy the run's verification map is stored
    Given a recorded learning loop and the workspace's verification policy
    When the loop's verification map is recorded
    Then the map is stored through the reports, under the run, as the map made from its log and archives
    And the run's verification map is served, and it is the experiment's check now
    And on the file store it is the file a person's command writes

  Scenario: B150.42 The stack's executor stores the map in its data directory
    Given a stack executor over a run's directory with the recorded loop's log and archives
    When it records the verification map
    Then the run's directory holds the map, and the reports read it back

  Scenario: B150.42 The projections show what a run records from now on
    Given a run recorded from now on: a journey with a title, a grade with its located failure, and a loop's end with its adopter
    When its case and its experiment are read
    Then the case's title is the recorded one and why is the grade's located failure
    And the loop's row names who adopted
    And a person who adopted reads as the role's id
