Feature: A change is screened at decisions, and every reading counts by task
  Under a spec's `harness.screen` a change set can be asked at recorded decisions before it
  is played, a measurement's arm without the change is read from the record, and a held-out
  reading counts one pair a task. Design note 166.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B166.9 A screen without a check of the processes is refused
    Given a harness spec with a screen and no check
    When it is loaded
    Then it is refused at "screen", saying "harness.check"

  Scenario: B166.9 A screen beside the arm played ahead is refused
    Given a harness spec with a screen, a check and the arm played ahead
    When it is loaded
    Then it is refused at "ahead", saying "read from the record"

  Scenario Outline: B166.9 A screen's sizes out of range are refused, naming the field
    Given a harness spec with a check and a screen whose <field> is <value>
    When it is loaded
    Then it is refused at "<field>", saying ""

    Examples:
      | field  | value |
      | asks   | 0     |
      | asks   | 21    |
      | guard  | 17    |
      | margin | 0     |
      | margin | 11    |

  Scenario: B166.9 A spec without a screen is recorded without the field
    Given a harness spec with a check and no screen
    When it is loaded
    Then it loads, and its record names no screen

  Scenario: B166.1 A screen's sizes are five asks, eight guard points and a margin of three unless written
    Given a harness spec with a check and an empty screen
    When it is loaded
    Then it loads with a screen of 5 asks, 8 guard points and a margin of 3

  # --- Part 1: the screen is a move and a reading ----------------------------------------------

  Scenario: B166.9 Without a screen in the spec the table of moves offers none, and one proposed is refused
    Given a loop's state without a screen that holds a change set written in this loop
    Then the legal moves hold no "screen"
    And a screen of that change set is refused, saying "harness.screen"

  Scenario Outline: B166.6 A screen's sizes outside the ceilings are refused, naming the size
    Given a loop's state under a screen that holds a change set written in this loop
    Then a screen of that change set with <name> <value> is refused, saying "<words>"

    Examples:
      | name  | value | words                                 |
      | asks  | 0     | asks is not a whole number from 1 to 20 |
      | asks  | 21    | asks is not a whole number from 1 to 20 |
      | guard | 17    | guard is not a whole number from 0 to 16 |

  Scenario: B166.2 No guard point comes from a held-out task
    Given right decisions of the tasks "7, 8, 15~pe48790f0, 20" where the tasks "8, 15" are held out
    When the guard points are ordered
    Then the guard points are of the tasks "7, 20"

  Scenario: B166.3 A guard candidate the start answers right 7 times of ten is not readable
    Then a guard candidate answered right 7 times of 10 by the start is not readable
    And one answered right 8 times of 10 is readable

  Scenario: B166.3 The guard is never above 16 points, whatever is asked
    Then a guard of 40 points is 16 points, and one of 8 is 8

  Scenario: B166.4 A screen that fixes no failure point says so, and ends a change set of the fixed order
    Given a failure point of task "t1" where the start is right 0 times of 10 and the change 0 of 5
    And a guard point of task "t7" at "fix_mms" where the start writes 10 times of 10 and the change 5 of 5
    When the screen is read with a margin of 3
    Then the reading says "fixes no failure point of 1"
    And the fixed order ends the change set, saying "fixed no failure point"

  Scenario: B166.5 A reply that proposes the expected write asks again, and is no break
    Given a failure point of task "t1" where the start is right 0 times of 10 and the change 5 of 5
    And a guard point of task "t7" at "fix_mms" where the start writes 10 times of 10 and the change proposes the write 5 times of 5
    When the screen is read with a margin of 3
    Then the reading holds 1 fix, 0 breaks and 1 point that asks again
    And the fixed order goes on to the trial

  Scenario: B166.1 A screen that fixes and breaks nothing more is followed by the trial
    Given a failure point of task "t1" where the start is right 1 times of 10 and the change 5 of 5
    And a guard point of task "t7" at "fix_mms" where the start writes 9 times of 10 and the change 4 of 5
    When the screen is read with a margin of 3
    Then the reading holds 1 fix, 0 breaks and 0 points that ask again
    And the reading says "fixes 1 of 1 failure points, breaks 0 of 1 guard points"
    And the fixed order goes on to the trial

  Scenario: B166.5 A screen that breaks a guard point names its task, its tool, the answers' classes and two answers
    Given a failure point of task "t1" where the start is right 0 times of 10 and the change 5 of 5
    And a guard point of task "t7" at "fix_mms" where the start writes 10 times of 10 and the change writes wrongly 4 times of 5
    When the screen is read with a margin of 3
    Then the reading holds 1 fix, 1 break and 0 points that ask again
    And the broken point's line names task "t7", "fix_mms", "4 wrong write, 1 expected write" and two answers
    And the reading says "broken at task t7, fix_mms" and "on playbook"
    And the fixed order ends the change set, saying "broke 1 of 1 guard points"

  Scenario: B166.6 After a screen that broke a guard point the lab agent may still implement, try and measure
    Given a loop's state under a screen that holds a change set whose screen broke a guard point
    Then the legal moves hold "implement", "trial" and "run_loop", and no second screen of it
    And the fixed order's next move is not a trial of that change set

  Scenario: B166.6 In the fixed order a change set is screened before its trial, and one that holds is tried
    Given a loop's state under a screen that holds a change set written in this loop
    Then the fixed order's next move is "screen"
    When its screen holds
    Then the fixed order's next move is "trial"

  Scenario: B166.3 Every write tool the agent used right comes before any tool's second point
    Given right decisions at the tools "book, book, book, cancel, change" and one kept turn
    When the guard points are ordered
    Then the first 3 guard points are at "book, cancel, change" and the kept turn follows them

  Scenario Outline: B166.8 A point is asked on only while its counts are between the bounds
    Given a <kind> point where the start is right <start> times of 10
    Then after 5 asks with <right> right it is <asked>

    Examples:
      | kind    | start | right | asked         |
      | guard   | 10    | 5     | not asked on  |
      | guard   | 10    | 0     | not asked on  |
      | guard   | 10    | 4     | asked on      |
      | failure | 0     | 5     | not asked on  |
      | failure | 0     | 0     | not asked on  |
      | failure | 0     | 1     | asked on      |

  Scenario: B166.8 A screen of 12 asks is asked in rounds of five, five and two
    Then a screen of 12 asks has the rounds "5, 5, 2" and one of 40 the rounds "5, 5, 5, 5"

  Scenario: B166.13 In the fixed order the clock shows the screen's seconds in a stage screen
    Given a loop whose implement ended at 100 s, whose screen was recorded at 160 s and whose trial ended at 400 s
    Then the clock's stage "screen" is 60 s and its stage "trial" 240 s

  Scenario: B166.13 Under the lab agent the screen's move is the stage, with its choosing apart
    Given a loop whose implement ended at 100 s, whose screen was recorded at 160 s and whose screen move, chosen in 10 s, ended at 161 s
    Then the clock's stage "screen" is 51 s and its stage "choosing" 10 s

  # --- Part 2: the arm without the change, from the record -------------------------------------

  Scenario: B166.11 A record that holds too few plays of one target gives no arm
    Given recorded replays of tasks "t1, t3" 2 times each in the run "exp-a"
    When the arm without the change is read for tasks "t1, t3" 3 times each
    Then no arm is read

  Scenario: B166.11 A record that holds no play of one target gives no arm
    Given recorded replays of tasks "t1, t3" 2 times each in the run "exp-a"
    When the arm without the change is read for tasks "t1, t5" 2 times each
    Then no arm is read

  Scenario: B166.10 A replay whose own arm was read from the record is not counted again
    Given recorded replays of tasks "t1, t3" 2 times each in the run "exp-a"
    And recorded replays of tasks "t1, t3" 2 times each in the run "exp-b" whose arm was read from "exp-a"
    When the arm without the change is read for tasks "t1, t3" 3 times each
    Then no arm is read

  Scenario: B166.10 The arm is read from the record, the most recent plays first
    Given recorded replays of tasks "t1, t3" 2 times each in the run "exp-new"
    And recorded replays of tasks "t1, t3, t5" 2 times each in the run "exp-old"
    When the arm without the change is read for tasks "t3, t1" 3 times each
    Then the arm holds 3 plays of each task, in the order asked
    And each task's plays are "exp-new" twice and then "exp-old" once
    And the arm names the runs "exp-new, exp-old"

  Scenario: B166.10 A visit of a process is the same target only for the same failed play
    Given recorded replays of the cancelled trip's Airline visit, of the play "e1", 2 times in the run "exp-a"
    When the arm without the change is read for that visit of the play "e2" 2 times
    Then no arm is read

  # --- B166.12: one pair a task ---------------------------------------------------------------

  Scenario: B166.12 Eighteen pairs of six tasks are read as six tasks
    Given held-out replays of 6 tasks 3 times a side: the change won every replay of 4 tasks, lost every replay of 1 and tied 1
    When they are judged by task for the quality route with a margin of 0.2
    Then the change is not adopted, and the words read "on its visits: passed 15 of 18 with the change, 6 of 18 without (won 12, lost 3; of 6 tasks won 4, lost 1, tied 1, p 0.19): not adopted"
    And the verdict holds 12 pairs won and 3 lost, and 4 tasks won, 1 lost and 1 tied

  Scenario: B166.12 The same replays read by pair pass the test
    Given held-out replays of 6 tasks 3 times a side: the change won every replay of 4 tasks, lost every replay of 1 and tied 1
    When they are judged for the quality route with a margin of 0.2
    Then the change is adopted, and the words read "on its visits: passed 15 of 18 with the change, 6 of 18 without (won 12, lost 3, p 0.02): adopted"
    And the verdict's record names no task count

  Scenario: B166.12 Four tasks won and none lost pass the test by task
    Given held-out replays of 6 tasks 3 times a side: the change won every replay of 4 tasks, lost every replay of 0 and tied 2
    When they are judged by task for the quality route with a margin of 0.2
    Then the change is adopted, and the words read "on its visits: passed 18 of 18 with the change, 6 of 18 without (won 12, lost 0; of 6 tasks won 4, lost 0, tied 2, p 0.06): adopted"

  Scenario: B166.12 A task is won when the change passed more of its replays
    Given held-out replays of 2 tasks 3 times a side where the change passed 2 and 1 replays and the start 1 and 1
    When they are judged by task for the quality route with a margin of 0.2
    Then the verdict holds 1 task won, 0 lost and 1 tied
