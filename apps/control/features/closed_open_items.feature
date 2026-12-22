Feature: The open items of steps 1 and 2, closed in the loop
  One kind of held-out: a class's learning tasks are learning-partition tasks and its held-out
  tasks held-out-partition tasks, where the record has partitions. A later deadline continues a
  chain its deadline stopped. A reference, a survey and a pinned set are read from the record
  before they are played. Design note 159, B159.46 to B159.48, in the synthetic world.

  Background:
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer

  # --- B159.46: one kind of held-out -------------------------------------------------------

  Scenario: B159.46 A class with fewer than two tasks in the held-out partition is no candidate
    Given the airline's tasks 0, 1, 3, 4 in the learning partition and 5 in the held-out partition
    And the telecom's tasks t1, t2, t3 in the learning partition and t4, t5, t6 in the held-out partition
    And a class spec for dev, kai
    When it runs 1 class loop
    Then loop 1's ranking sets Dev aside and the loop is Kai's
    And loop 1's class has its learning tasks among t1, t2, t3 and holds out t4, t5, t6

  Scenario: B159.46 A planner's class with fewer than two held-out tasks is discarded for the fixed class
    Given a planner that names Dev's class "acts on records it did not look up" over tasks 0, 1, 3, 7, 9 at the harness
    And the airline's tasks 0, 1, 3, 7 in the learning partition and 4, 5, 9 in the held-out partition
    And a class spec for dev, kai
    When it runs 1 class loop
    Then loop 1 named the fixed class, discarding the planner's because "it has 1 tasks in the held-out partition, fewer than 2"
    And loop 1's class has its learning tasks among 0, 1, 3 and holds out 4, 5

  Scenario: B159.46 A class's learning tasks are learning-partition tasks, its held-out tasks the held-out partition's
    Given a context change for Dev that fixes its class on every task
    And the airline's tasks 0, 1 in the learning partition and 3, 4, 5 in the held-out partition
    And a class spec for dev, kai
    When it runs 1 class loop
    Then loop 1's class has its learning tasks among 0, 1 and holds out 3, 4, 5
    And the step's learners read the visits of tasks 0, 1 only, and its replays played tasks 3, 4, 5

  Scenario: B159.46 Control assigns the partitions of the named agents' departments before the first survey
    Given a class spec for dev, kai
    When it runs 2 class loops
    Then the airline's and the telecom's partitions were assigned with the experiment's first seed before any survey was played
    And loop 2 assigned none

  Scenario: B159.46 With no partition for any of the class's tasks, the split is note 158's
    Given a class spec for dev, kai
    When it runs 1 class loop
    Then loop 1's class has 2 learning tasks and 3 held out, drawn from all its tasks

  # --- B159.47: a later deadline continues a chain ---------------------------------------------

  Scenario: B159.47 A stop for another reason than the deadline is replayed
    Given a synthetic world where no agent fails a survey task
    And a class spec for dev, kai
    When it is submitted for 2 loops with 400 minutes before the deadline
    Then loop 1 records that the chain stops because no agent has a failure class left
    When it is submitted again with 800 minutes before the deadline
    Then no run records that the chain is resumed, and no run records anything more

  Scenario: B159.47 A deadline under which the loop still does not fit replays the stop
    Given a class spec for dev, kai
    When it is submitted for 2 loops with 100 minutes before the deadline
    Then loop 1 records that the chain stops for the deadline, and plays the final checkpoint
    When it is submitted again with 110 minutes before the deadline
    Then no run records that the chain is resumed, and no run records anything more

  Scenario: B159.47 A deadline stop submitted again with no deadline is replayed
    Given a class spec for dev, kai
    When it is submitted for 2 loops with 100 minutes before the deadline
    And it is submitted again with no deadline
    Then no run records that the chain is resumed, and no run records anything more

  Scenario: B159.47 A later deadline resumes the run that recorded the stop, and the seeds after it run
    Given a class spec for dev, kai
    When it is submitted for 3 loops with 100 minutes before the deadline
    Then loop 1 records that the chain stops for the deadline, and plays the final checkpoint
    And loops 2 and 3 end at once, saying the chain stopped before learning loop 1
    When it is submitted again with 600 minutes before the deadline
    Then loop 1 records that the chain is resumed with the new deadline, ranks after it and runs its loop
    And loops 2 and 3 record that the chain is resumed, and loop 2 runs its loop
    And every run is finished, and no earlier run's stop stands
    And loop 1 keeps the final checkpoint its stop played and plays no other
    And loop 3, the chain's end, plays the final checkpoint

  Scenario: B159.47 The chain's end plays its own final checkpoint after a resume
    Given a class spec for dev, kai
    When it is submitted for 1 loop with 100 minutes before the deadline
    And it is submitted again with 600 minutes before the deadline
    Then loop 1 records that the chain is resumed with the new deadline, ranks after it and runs its loop
    And loop 1 holds two final checkpoints, the stop's and its own after the resume, played as two works
    And loop 1 ends once more, after its own final checkpoint

  Scenario: B159.47 A run resumed and finished is not resumed again
    Given a class spec for dev, kai
    When it is submitted for 1 loop with 100 minutes before the deadline
    And it is submitted again with 600 minutes before the deadline
    And it is submitted again with 900 minutes before the deadline
    Then loop 1 records one resume, and its third start records nothing

  # --- B159.48: a measurement is read from the record -----------------------------------------

  Scenario: B159.48 A run of another baseline condition version is never read
    Given the record holds a run "exp-earlier-layers-s5" of another baseline condition version, with its reference, surveys and pinned sets
    And a class spec for dev, kai with a pinned set, three plays and ten reference plays
    When it runs 1 class loop
    Then loop 1 played its reference, both surveys and both pinned sets, and copied none

  Scenario: B159.48 A recorded survey that does not say its configuration is not copied
    Given the record holds a run "exp-earlier-layers-s0" of this start, with its reference, surveys and pinned sets
    And its surveys do not say the configuration they were played on
    And a class spec for dev, kai with a pinned set, three plays and ten reference plays
    When it runs 1 class loop
    Then loop 1 played both surveys

  Scenario: B159.48 A recorded survey of other tasks is not copied
    Given the record holds a run "exp-earlier-layers-s0" of this start that surveyed four tasks an agent
    And a class spec for dev, kai with a pinned set, three plays and ten reference plays
    When it runs 1 class loop
    Then loop 1 played both surveys

  Scenario: B159.48 A recorded pinned set of other plays is played again, beside a copied survey
    Given the record holds a run "exp-earlier-layers-s0" of this start, with its reference, surveys and pinned sets
    And a class spec for dev, kai with a pinned set of 6 plays, three plays and ten reference plays
    When it runs 1 class loop
    Then loop 1 copied both surveys from "exp-earlier-layers-s0" and played both pinned sets, 6 plays a task

  Scenario: B159.48 A first loop copies the reference, the surveys and the pinned sets of the newest run of its start
    Given the record holds a run "exp-older-layers-s0" of this start, with its reference, surveys and pinned sets
    And the record holds a newer run "exp-newer-layers-s0" of this start, with its reference, surveys and pinned sets
    And a class spec for dev, kai with a pinned set, three plays and ten reference plays
    When it runs 1 class loop
    Then loop 1 recorded the reference, both surveys and both pinned sets of "exp-newer-layers-s0", its source named, and played none of them
    And loop 1 ranked its agents and ran its loop on them

  Scenario: B159.48 An agent the record holds no survey of is played
    Given the record holds a run "exp-earlier-layers-s0" of this start that surveyed dev only
    And a class spec for dev, kai with a pinned set, three plays and ten reference plays
    When it runs 1 class loop
    Then loop 1 copied Dev's survey and pinned set from "exp-earlier-layers-s0" and played Kai's

  Scenario: B159.48 With no such run in the record, the reference is played
    Given a class spec for dev, kai with a pinned set, three plays and ten reference plays
    When it runs 1 class loop
    Then loop 1 played its reference, both surveys and both pinned sets, and copied none
