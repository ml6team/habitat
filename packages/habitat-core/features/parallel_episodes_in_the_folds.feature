Feature: Parallel episodes of one task pair with their own starts in every fold
  A gate runs its two arms on the same task at once (design note 069). The folds that pair an
  episode's grade, handoff and completion with its start do so by the episode's id, as the
  log's check does, and fall back to the agent, department and case or task when the start
  names no id. Design note 085.

  Scenario: B085.1 Two parallel handed-off episodes of one task each raise one request
    Given two episodes of task "4" by "ava", started as "ep-a" and "ep-b" and both handed off
    And their events interleaved as: start a, start b, grade a, grade b, complete a, complete b
    When the due requests are folded
    Then exactly one handoff request is due on each of "ep-a" and "ep-b"

  Scenario: B085.1 Any interleaving of parallel handed-off episodes raises one request each
    Given any number of parallel handed-off episodes of one task, their events in any interleaving
    When the due requests are folded
    Then each episode has exactly one handoff request, naming its own id

  Scenario: B085.3 A sealed episode beside an open one of the same task stays sealed, and only it
    Given an episode of task "4" by "ava" started as "ep-sealed" on the sealed split
    And an episode of task "4" by "ava" started as "ep-open" on the validation split
    And their events interleaved as: start sealed, start open, grade sealed, grade open, complete open, complete sealed
    When the sealed subjects are folded
    Then "ep-sealed" is sealed
    And "ep-open" is not sealed

  Scenario: B085.4 The scorecard counts two parallel episodes of one task, each with its own outcome
    Given two episodes of task "4" by "ava", started as "ep-a" and "ep-b", "ep-a" passed with 1000 tokens and "ep-b" failed with 3000 tokens
    And their events interleaved as: start a, start b, grade b, grade a, complete b, complete a
    When the scorecard is folded
    Then the agent "ava" has 2 episodes and 1 resolved
    And its tokens per resolved task are 4000

  Scenario: B085.6 Episodes whose starts name no id pair by their case, as before
    Given a floor day where "ava" handed off case "case-1" while her case "case-2" of the same task was open, and handed off "case-2" too
    When the due requests are folded
    Then exactly one handoff request is due on each of the cases "case-1" and "case-2"

  Scenario: B085.6 A start without an id pairs with its task's events in order
    Given two episodes of task "4" by "ava" whose starts name no id, one after the other, the first handed off
    When the due requests are folded
    Then exactly one handoff request is due, on the first episode

  Scenario: B085.7 Raising what is due, then folding again, finds nothing under parallel episodes
    Given any number of parallel handed-off episodes of one task, their events in any interleaving
    When what is due is appended and the due requests are folded again
    Then nothing more is due
    And the log checks clean
