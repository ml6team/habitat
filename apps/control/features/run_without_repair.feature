Feature: A run that needs no repair, the pinned set, and a recorded change measured again
  Design note 159 §6 and §8, build step 1, in the synthetic world through the runner. A step
  stopped after its change was proposed and screened reads both back. A positive step replays
  the agent's pinned set beside its held-out tasks, in the canary tasks' place. A spec can
  name a run whose class and proposed change it measures again.

  Background:
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer

  Scenario: B159.9 A step stopped at its replays reads its recorded change and screen when run again
    Given a context change for Dev that fixes its class on every task
    And a class spec for dev with a pinned set
    And a service that stops at the step's first replays
    When the loop runs, stops, and is run again
    Then the learners were asked once and the screen once
    And the context step was adopted, its screen's verdict the recorded one

  Scenario: B159.7 A step's replays are asked under a work that names the change
    Given a context change for Dev that fixes its class on every task
    And a class spec for dev with a pinned set
    When it runs 1 class loop
    Then the held-out and pinned replays were asked under works that end in the candidate's digest

  Scenario: B159.12 The pinned set is the tasks the survey passed that pass 3 of 4 plays
    Given a class spec for dev with a pinned set
    When it runs 1 class loop
    Then Dev's survey-passed tasks 10, 11 and 12 were each played 4 times on the start's configuration
    And Dev's pinned set is tasks 10, 11 and 12, recorded once with every play

  Scenario: B159.12 A later loop copies the pinned set and plays none
    Given a class spec for dev, kai with a pinned set
    When it runs 2 class loops
    Then loop 2 recorded each agent's pinned set from loop 1's run and played none

  Scenario: B159.14 A positive step replays the pinned set beside the held-out tasks, and no canary task
    Given a context change for Dev that fixes its class on every task
    And a class spec for dev with a pinned set
    When it runs 1 class loop
    Then loop 1 replayed its held-out tasks and its three pinned tasks 2 times a side, and no canary task
    And the screen's canary decisions were at pinned tasks
    And the context step was adopted, its reasons giving the pinned set's passes

  Scenario: B159.3 A change whose pinned set falls more than the margin is not adopted
    Given a context change for Dev that fixes its class and breaks the tasks it passed
    And a class spec for dev with a pinned set
    When it runs 1 class loop
    Then the context step was not adopted, its reasons saying its pinned set fell more than the margin

  Scenario: B159.13 An agent with no pinned task is judged on its held-out pairs alone
    Given a world where the tasks Dev's survey passed fail when played again, and a context change fixes its class
    And a class spec for dev with a pinned set
    When it runs 1 class loop
    Then Dev's pinned set is empty, and the context step's reasons say "no pinned set"

  Scenario: B159.16 A named run's class and change are measured again, with no planner, learner or screen
    Given a context change for Dev that fixes its class on every task
    And a run that named Dev's class and proposed a change for it, named "sim-earlier"
    And a class spec for dev with a pinned set that measures the change of "sim-earlier" again
    When it runs 1 class loop
    Then no planner, learner or screen was asked
    And the loop recorded the class and the change of "sim-earlier", each with its source
    And the context step was adopted on its held-out replays, its reasons saying the change was copied

  Scenario: B159.2 A named run with no class for the agent fails before anything is played
    Given a run that surveyed dev and kai, named "sim-earlier"
    And a class spec for dev with a pinned set that measures the change of "sim-earlier" again
    When it runs 1 class loop and fails
    Then it failed saying "sim-earlier" recorded no class for Dev, and nothing was replayed
