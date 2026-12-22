Feature: Learning a failure class, not a task
  A loop learns one failure class of one agent: a way it fails across several tasks of its
  department. The survey plays the agent's train tasks alone; the class's tasks are split into
  learning tasks the learner sees and held-out tasks it never sees; a change that carries the
  learning tasks' specifics is refused by a string check. Design note 158 §1 to §4 and §8.

  Scenario Outline: B158.1 A classes spec that is not a chained scenarios spec, names an agent twice, or keeps a models layer, is refused
    Given a classes spec for <agents> that is <shape>
    When it is loaded
    Then it is refused, naming "classes"

    Examples:
      | agents   | shape            |
      | dev, kai | not chained      |
      | dev, kai | not on scenarios |
      | dev, dev | plain            |
      | dev, kai | with models      |

  Scenario Outline: B158.2 Class settings out of bounds are refused
    Given a classes spec for dev, kai whose <field> is <value>
    When it is loaded
    Then it is refused, naming "<field>"

    Examples:
      | field          | value |
      | survey         | 3     |
      | survey         | 61    |
      | least          | 3     |
      | learning       | 6     |
      | replays        | 1     |
      | pairs          | 61    |
      | canaries       | 5     |
      | canary_replays | 1     |

  Scenario: B158.2 The recommended class settings load
    Given a classes spec for dev, kai that is plain
    When it is loaded
    Then it loads with a survey of 24, classes of at least 5, 3 learning tasks, 6 replays, 18 pairs, 2 canaries at 4 replays

  Scenario: B158.6 The leak list holds the records' specifics and not what the policy or the tools hold
    Given learning records that say "Please cancel ZFA04Y, my flight DFW to EWR on May 17 (2024-05-17), I am in Dallas and paid 1250.50; please check 24 bags" and call cancel_reservation
    And a policy that says "Cancel a reservation only after the user confirms. EWR is a hub."
    When the leak list is built
    Then it holds "ZFA04Y", "DFW", "May 17", "2024-05-17", "Dallas" and "1250.50"
    And it does not hold "EWR", "Please", "24" or "cancel_reservation"

  Scenario: B158.5 A change whose added lines carry a specific is refused, naming it
    Given learning records that say "Please cancel ZFA04Y, my flight DFW to EWR on May 17" and call cancel_reservation
    And a policy that says "Cancel a reservation only after the user confirms."
    When a change adds "+ p1: when the customer says May 17, keep the DFW leg" and removes "- p0: old DFW line"
    Then it leaks "DFW" and "May 17"

  Scenario: B158.5 A change that carries no specific passes
    Given learning records that say "Please cancel ZFA04Y, my flight DFW to EWR on May 17" and call cancel_reservation
    And a policy that says "Cancel a reservation only after the user confirms."
    When a change adds "+ p1: list the user's reservations by date and call cancel_reservation for each duplicate the user confirms"
    Then it leaks nothing

  Scenario: B158.7 The survey draws at most its size from the train tasks, the evaluation layout's left out
    Given train tasks 0, 1, 3, 4, 5, 7, 9, 10, 11, 12, 14, 15, 17, 20, 21, 23, 27, 33, 34, 36, 40, 41, 46, 49
    And the evaluation layout plays tasks 14~pe48790f0 and 33~p06485234
    When the survey draws at most 24 with seed 0
    Then it draws 22 tasks, neither 14 nor 33
    And when it draws at most 10 with seed 0 twice, both draws are the same 10 tasks

  Scenario: B158.12 Candidate classes are failed visits by kind, small groups and used tasks left out
    Given a survey of dev with failures transfer at 1, 2, 3, 4, 5, 6; missing_write at 7, 8, 9; wrong_write at 10, 11, 12, 13, 14; an ending at 15; and passes at 16, 17, 18
    When its candidate classes of at least 5 are found, task 6 used before
    Then they are wrong_write with 10, 11, 12, 13, 14 and transfer with 1, 2, 3, 4, 5, in that order

  Scenario Outline: B158.13 A class is split into learning and held-out tasks, with enough replays
    Given a class of <n> tasks
    When it is split with at most 3 learning tasks, 6 replays and 18 pairs
    Then it has <learning> learning tasks and <held> held out, each replayed <k> times a side

    Examples:
      | n  | learning | held | k |
      | 5  | 2        | 3    | 6 |
      | 6  | 3        | 3    | 6 |
      | 10 | 3        | 7    | 6 |

  Scenario: B158.13 Five tasks with a learning maximum of two hold three out
    Given a class of 5 tasks
    When it is split with at most 2 learning tasks, 4 replays and 18 pairs
    Then it has 2 learning tasks and 3 held out, each replayed 6 times a side

  Scenario: B158.13 Canaries are drawn from the tasks the survey passed
    Given a survey of dev with failures transfer at 1, 2, 3, 4, 5; and passes at 16, 17, 18
    When 2 canaries are drawn for loop 1
    Then they are 2 of 16, 17, 18, the same each time

  Scenario Outline: B158.14 A planner's class that fails a check is discarded with its reason
    Given a survey of dev with failures transfer at 1, 2, 3, 4, 5, 6; missing_write at 7, 8, 9; and passes at 16, 17, 18
    And task 6 used before, and records of task 2 that say "user mia_li_3668"
    When the planner names the class "<statement>" with tasks <tasks> at the <layer>
    Then it is discarded because "<why>"

    Examples:
      | statement                                       | tasks         | layer   | why                                          |
      | hands the customer over while steps remain      | 1, 2, 3, 4    | prompt  | it names 4 tasks, fewer than 5               |
      | hands the customer over while steps remain      | 1, 2, 3, 4, 6 | prompt  | it names tasks an earlier loop used: 6       |
      | hands the customer over while steps remain      | 1, 2, 3, 4, 16| prompt  | it names tasks the survey did not fail: 16   |
      | hands the customer over while steps remain      | 1, 2, 3, 4, 5 | model   | its layer model is not one of the spec's     |
      | hands mia_li_3668 over while steps remain       | 1, 2, 3, 4, 5 | prompt  | its statement carries specifics: mia_li_3668 |

  Scenario: B158.14 A planner's class that passes every check is used, across kinds
    Given a survey of dev with failures transfer at 1, 2, 3, 4, 5, 6; missing_write at 7, 8, 9; and passes at 16, 17, 18
    And task 6 used before, and records of task 2 that say "user mia_li_3668"
    When the planner names the class "asks for identifiers it can look up" with tasks 1, 2, 7, 8, 9 at the harness
    Then it is used

  Scenario: B158.15 With no usable planner's class, the largest candidate is the class, its layer by kind
    Given a survey of dev with failures tool_error at 1, 2, 3, 4, 5, 6; wrong_write at 7, 8, 9, 10, 11; and passes at 16, 17
    When the fixed class of at least 5 is taken
    Then it is tool_error with 1, 2, 3, 4, 5, 6 at the harness, said "does not recover after a tool error"

  Scenario: B158.17 Loops take the spec's agents in turn, skipping one with no class left
    Given the agents dev, kai
    Then loop 1 is dev's, loop 2 kai's and loop 3 dev's
    And with only kai holding a class, loop 1 is kai's
    And with no agent holding a class, loop 1 is nobody's

  Scenario: B158.22 Canaries that lose more pairs than they win refuse the change
    Given canary replays where the change won 0 pairs and lost 2 of 8
    When the canaries are judged
    Then they refuse the change, saying "on its canaries: passed 6 of 8 with the change, 8 of 8 without (won 0, lost 2): not adopted"

  Scenario: B158.23 Canaries that lose no more than they win let the change through
    Given canary replays where the change won 1 pairs and lost 1 of 8
    When the canaries are judged
    Then they let the change through, saying "on its canaries: passed 7 of 8 with the change, 7 of 8 without (won 1, lost 1)"

  # Design note 159, the open items of steps 1 and 2: one kind of held-out (B159.46).

  Scenario: B159.46 A group with fewer than two tasks in the held-out partition is no candidate
    Given a survey of dev with failures transfer at 1, 2, 3, 4, 5, 6; wrong_write at 10, 11, 12, 13, 14; and passes at 16, 17, 18
    And tasks 1, 2, 3, 10, 11, 12, 13 in the learning partition and tasks 4, 5, 6, 14 in the held-out partition
    When its candidate classes of at least 5 are found, task 99 used before
    Then the only candidate is transfer with 1, 2, 3, 4, 5, 6

  Scenario Outline: B159.46 A planner's class short of its partitions is discarded with its reason
    Given a survey of dev with failures transfer at 1, 2, 3, 4, 5, 6; missing_write at 7, 8, 9; and passes at 16, 17, 18
    And task 99 used before, and records of task 2 that say "user mia_li_3668"
    And tasks <learning> in the learning partition and tasks <held> in the held-out partition
    When the planner names the class "hands the customer over while steps remain" with tasks 1, 2, 3, 4, 5 at the prompt
    Then it is discarded because "<why>"

    Examples:
      | learning      | held          | why                                                     |
      | 1, 2, 3, 4    | 5, 6          | it has 1 tasks in the held-out partition, fewer than 2  |
      | 1, 2, 3, 4, 5 | 8, 9          | it has 0 tasks in the held-out partition, fewer than 2  |
      | 6, 7          | 1, 2, 3, 4, 5 | it has no task in the learning partition                |

  Scenario: B159.46 A class is split by its tasks' partitions
    Given a class of 8 tasks
    And tasks 1, 2, 3, 4, 5 in the learning partition and tasks 6, 7, 8 in the held-out partition
    When it is split by its partitions with at most 3 learning tasks
    Then its learning tasks are 3 of 1, 2, 3, 4, 5 and its held-out tasks are 6, 7, 8, the same each time

  Scenario: B159.46 A task with no partition among partitioned ones is in neither part
    Given a class of 6 tasks
    And tasks 1, 2 in the learning partition and tasks 4, 5 in the held-out partition
    When it is split by its partitions with at most 3 learning tasks
    Then its learning tasks are 2 of 1, 2 and its held-out tasks are 4, 5, the same each time

  Scenario: B159.46 A task with a persona's suffix is in its base task's partition
    Given a class of the tasks 1~pa1, 2~pb2, 3, 4~pc3
    And tasks 1, 3 in the learning partition and tasks 2, 4 in the held-out partition
    When it is split by its partitions with at most 3 learning tasks
    Then its learning tasks are 2 of 1~pa1, 3 and its held-out tasks are 2~pb2, 4~pc3, the same each time

  Scenario: B159.46 With no partition for any of its tasks, the split is B158.13's
    Given a class of 5 tasks
    And tasks 20, 21 in the learning partition and tasks 22, 23 in the held-out partition
    When it is split with at most 3 learning tasks, 6 replays and 18 pairs
    Then it has 2 learning tasks and 3 held out, each replayed 6 times a side
