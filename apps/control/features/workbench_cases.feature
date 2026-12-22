Feature: Cases are served as a list and one case at a time
  A case is one piece of work from its source to its outcome: a journey played once, a floor
  case or a lone episode, keyed by its run and its id. The list holds finished cases and
  cases handed to a person, newest first; one case shows its path, the step that decided it,
  and its other way when a learning loop played it both ways. Design note 150 §1 and §6.

  Scenario: B150.5 A sealed episode's case is unknown, and no store is asked
    Given a record in which a run holds an episode on the sealed split
    When the cases of that run are listed
    Then no row is the sealed episode's and the counts leave it out
    When the sealed episode's case is asked of its run
    Then the answer is 404
    And no archive and no call was read

  Scenario: B150.11 A run that is none, and a case that is not in the named run, are refused
    Given the recorded experiment and two small runs
    When the cases of a name that is no run are listed
    Then the answer is 404
    When a case of one run is asked of another run
    Then the answer is 404
    When a case is asked of a name that is no run
    Then the answer is 404

  Scenario: B150.17 Two runs holding the same journey id each answer with their own case
    Given the recorded experiment and two small runs
    When the shared journey's case is asked of each small run
    Then each answer is that run's own case, with its own outcome and episode
    And each run's list holds only its own cases

  Scenario: B150.39 The list is newest first, and the counts equal the rows under each filter
    Given the recorded experiment and two small runs
    When the experiment's cases are listed
    Then they are the cases of its runs of the processes, newest first
    And a learning loop's practice episodes are none of them
    And under each filter the rows are that outcome's and as many as its count
    And each row names its learning loop and how it was played

  Scenario: B150.39 A case not verified and a case handed to a person are listed as such
    Given the recorded experiment and two small runs
    When the cases of the second small run are listed
    Then the ungraded episode's case is not verified and the case a person is asked about is handed to a person
    And neither is among the wrong ones, and the counts say one of each

  Scenario: The list is served in pages
    Given the recorded experiment and two small runs
    When the experiment's cases are listed four at a time
    Then the pages hold every case once, in the list's order, and the last names no next page

  Scenario: The list takes an agent
    Given the recorded experiment and two small runs
    When the experiment's cases are listed for one agent
    Then every row has a step of that agent, and the counts are those rows'

  Scenario: A case shows its path, the step that decided it and why
    Given the recorded experiment and two small runs
    When the shopping trip played after learning loop 3's adoption is asked
    Then its path lists its two steps in order with who did each, what they did and each outcome
    And the step that decided the wrong outcome is marked, with the agent's messages and actions in order
    And why is where the grader located the failure, in the tool's title
    And only the step with recorded calls says it is recorded

  Scenario: B150.19 A case of a loop that adopted has its other way at the same step
    Given the recorded experiment and two small runs
    When the shopping trip played after learning loop 3's adoption is asked
    Then its other way is the case of the loop's start with the same journey, played the old way
    And the other way's lines are what was done at the same step of that case
    When that other case is asked of the run that played it
    Then its own other way is the case of the loop before it, which it was the new way of
    When a case of the loop that adopted nothing is asked
    Then it has no other way
    When a case of the baseline condition is asked
    Then its other way is the first loop's new way of the same journey
