Feature: The arm without the change is played ahead
  A loop measures a change set against the agent without it: at its trial and at the gate.
  The arm without the change plays the loop's start configuration, which is known when the
  diagnosis is chosen. Under a spec's `harness.ahead` control starts those replays as the
  plan is asked for, and the trial and the gate play the changed arm alone and read the other.
  The synthetic world's loops, through the runner, with what the executor was asked for
  recorded. Design note 165.

  Background:
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer
    And a harness spec for dev, kai

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B165.6 A spec without ahead plays both arms in every replay and none ahead
    Given a context change for Kai that fixes its class on every task
    When it runs 1 harness loop
    Then no replay of loop 1 was played ahead
    And loop 1's trial and held-out replays each played 2 configurations

  Scenario: B165.4 An arm is played ahead once in a loop
    Given the spec plays the arm without the change ahead
    And a context change for Kai that fixes its class on every task
    When it runs 1 harness loop
    Then every replay ahead of loop 1 was asked for once

  Scenario: B165.5 A replay with other targets than were played ahead plays both arms itself
    Given replays played ahead for the targets "t1, t2" twice a side
    When a pair is replayed for the targets "t1, t3" twice a side
    Then the executor played 2 configurations for the pair

  Scenario: B165.5 A replay of more replays than were played ahead plays both arms itself
    Given replays played ahead for the targets "t1, t2" twice a side
    When a pair is replayed for the targets "t1, t2" 3 times a side
    Then the executor played 2 configurations for the pair

  Scenario: B165.7 A replay ahead that failed fails the move that reads it
    Given replays ahead for the targets "t1, t2" that fail with "the episode could not be played"
    When a pair is replayed for the targets "t1, t2" twice a side
    Then the pair fails with "the episode could not be played"

  # --- What happens ---------------------------------------------------------------------------

  Scenario: B165.1 Asking for a plan starts the arms without the change
    Given the spec plays the arm without the change ahead
    And a context change for Kai that fixes its class on every task
    When it runs 1 harness loop
    Then loop 1 played ahead the trial's tasks and the held-out tasks with the loop's start configuration alone
    And the replays ahead were asked for before the performance agent was asked for a change set

  Scenario: B165.2 The trial and the gate play the changed arm alone and record both arms
    Given the spec plays the arm without the change ahead
    And a context change for Kai that fixes its class on every task
    When it runs 1 harness loop
    Then loop 1's trial and held-out replays each played 1 configuration, the changed one
    And loop 1's trial and held-out records hold both arms, as many plays a side

  Scenario: B165.3 The loop's result is the one it has without ahead
    Given the spec plays the arm without the change ahead
    And a context change for Kai that fixes its class on every task
    When it runs 1 harness loop
    Then loop 1's result is "adopted" with both arms' counts on the trial and the held-out tasks, the pinned set's and a gain of 100 points

  Scenario: B165.2 A pair read from a replay ahead holds that replay's visits
    Given replays played ahead for the targets "t1, t2" twice a side
    When a pair is replayed for the targets "t1, t2" twice a side
    Then the executor played 1 configuration for the pair
    And the pair's arm without the change is the replay played ahead

  Scenario: B165.9 A pair of fewer replays reads each target's first replays played ahead
    Given replays played ahead for the targets "t1, t2" twice a side
    When a pair is replayed for the targets "t1, t2" 1 times a side
    Then the executor played 1 configuration for the pair
    And the pair's arm without the change holds replay 1 of "t1, t2" played ahead

  Scenario: B165.9 A pair of some of the targets reads those targets' replays played ahead
    Given replays played ahead for the targets "t1, t2, t3" twice a side
    When a pair is replayed for the targets "t3, t1" twice a side
    Then the executor played 1 configuration for the pair
    And the pair's arm without the change holds replays 1, 2 of "t3, t1" played ahead

  Scenario: B165.8 A spec that does not set ahead keeps its digest
    Then a harness spec without ahead is written as it was before, and one with it holds "ahead"
