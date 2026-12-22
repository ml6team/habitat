Feature: The scorecard is one fold of the log at three levels
  Success, cost and the people's share, per agent, per department and for the environment,
  with the same definitions at every level, computed from episodes and requests. Every
  people measure is shown counting simulated people's answers and counting real people's
  only. Design notes 059 and 062.

  Scenario: B062.1 Simulated people's answers never count as real people's
    Given a run in which "ava" completed 4 retail episodes, 2 of them passed
    And a simulated person reviewed 2 of them, both "ok"
    When the scorecard is folded
    Then the environment's verification counting all answers is 0.5
    And the environment's verification counting real people only is 0.0
    And the environment's agreement counting real people only is none

  Scenario: B062.2 A person in the agent's seat is not an agent's work
    Given a run in which "ava" completed 2 retail episodes, 1 of them passed
    And a person in the agent's seat completed 1 retail episode that passed
    When the scorecard is folded
    Then the environment counts 2 episodes with success 0.5
    And no scope is named "human"

  Scenario: B062.3 Measures without data are none, not zero
    Given a run in which "ava" completed 2 retail episodes, 1 of them passed, without judges, prices or terminations
    When the scorecard is folded
    Then "ava"'s completion, quality, token cost and closure are none

  Scenario: B062.4 Without a pass, cost per resolved task is none
    Given a run in which "ava" completed 2 retail episodes, 0 of them passed, using 1000 tokens and 10 seconds each
    When the scorecard is folded
    Then "ava"'s tokens per resolved task and seconds per resolved task are none
    And "ava"'s tokens per episode are 1000

  Scenario: B059.5 A warranted handoff is not rework; an unwarranted one is, even when it passed
    Given a run in which "ava" handed off two passed retail episodes, one on a task whose gold has a handoff
    And "ava" completed 1 more retail episode that failed
    When the scorecard is folded
    Then "ava"'s rework rate is 2 of 3

  Scenario: B062.6 Agreement between people and the grader
    Given a run in which "ava" completed 5 retail episodes, reviewed by a person as "ok" on a pass, "rework" on a fail, "ok" on a fail, "rework" on a pass and "grade_wrong" on a pass
    When the scorecard is folded
    Then "ava"'s agreement counting real people only is 0.4
    And "ava"'s observed rework counting real people only is 0.4

  Scenario: B062.8 Requests per route and loop, with the time each waited
    Given a run with a handoff request answered by a real person after 30 seconds
    And a handoff request answered by a simulated person after 90 seconds
    And a gate request withdrawn by the system
    And a sampled review request still open
    When the scorecard is folded
    Then the environment's review desk in the loop shows 2 raised, 1 answered by a real person, 1 by a simulated person, 0 open, 120 seconds waited
    And the environment's gate in the loop shows 1 raised, 1 withdrawn, 0 open
    And the environment's review desk on the loop shows 1 raised, 1 open
    And the environment's time waiting for a person is 120 seconds counting all answers and 30 seconds counting real people only

  Scenario: B062.8 An alarm raised by the governance work counts on the alarms route
    Given a run with a canary alarm "canary-span-1" acknowledged by a real person after 60 seconds
    When the scorecard is folded
    Then the environment's alarms on the loop shows 1 raised, 1 answered by a real person, 0 by a simulated person, 0 open, 60 seconds waited

  Scenario: B062.9 Origination counts people's drafts, and learned descendants as AI's
    Given a run in which "ava" has the seed context and a harness candidate a person drafted promoted
    And "ben" has a learned context promoted over its seed
    When the scorecard is folded
    Then "ava"'s origination share on the context layer is 1.0 and on the harness layer is 1.0
    And "ben"'s origination share on the context layer is 0.0
    And the environment's origination share on the context layer is 0.5

  Scenario: B062.10 Artefact rework and decided count people's answers, simulated apart
    Given a run in which "ava" has two context candidates recommended by the gate
    And a person promoted the first and later rolled it back
    And a simulated person declined the second through its request
    When the scorecard is folded
    Then "ava"'s artefact rework on the context layer is 1.0 counting all answers and 0.5 counting real people only
    And "ava"'s decided share is 1.0 counting all answers and 0.5 counting real people only

  Scenario: B062.7 A department weighs its episodes, not its agents
    Given a run in which "ava" completed 8 retail episodes, 8 of them passed
    And "ben" completed 2 retail episodes, 0 of them passed
    When the scorecard is folded
    Then the department "retail" has success 0.8
    And the environment has success 0.8

  Scenario: B059.12 The scorecard folds the same twice, and matches the golden numbers
    Given the people fixture run
    When the scorecard is folded twice
    Then both results are equal
    And they equal the golden numbers the web's fold is checked against

  # Design note 093: the simulated people's tokens and cost, on the scopes of their requests.

  Scenario: B093.11 The simulated people's calls count on the scopes of their requests
    Given a run with a handoff request answered by a simulated person after 30 seconds
    And a gate request for "ava" that is still open
    And a simulated-person call priced at 0.002 dollars on the handoff request
    And an unpriced simulated-person call on the gate request
    When the scorecard is folded with the simulated people's calls
    Then "ava"'s people cost is 2 calls, 1 priced, at 0.002 dollars
    And "retail"'s people cost is 1 calls, 1 priced, at 0.002 dollars
    And the environment's people cost is 2 calls, 1 priced, at 0.002 dollars
    And the environment's token cost is the agent's alone

  Scenario: B093.11 Folded from the log alone, no scope has a people cost
    Given a run with a handoff request answered by a simulated person after 30 seconds
    When the scorecard is folded
    Then no scope has a people cost
