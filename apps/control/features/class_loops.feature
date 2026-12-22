Feature: Learning loops that learn a failure class
  Under `classes`, the experiment first surveys each named agent's train tasks, played alone.
  Each loop then names one failure class of one agent across several of those tasks, shows its
  learners only its learning tasks, refuses a change that carries their specifics, runs one
  step at the layer the class names, and measures the change on held-out tasks of the class
  and on canary tasks the agent passed. Design note 158, in the synthetic world.

  Background:
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer

  Scenario: B158.1 A class spec naming a seat of a team fails before its survey
    Given a class spec for jun, kai
    When it runs 1 class loop, expecting it to fail
    Then it failed saying "jun" is not an agent seated alone at a store, and no survey was played

  Scenario: B158.7 The survey plays each agent's train tasks alone, the evaluation layout's left out, all at once
    Given a class spec for dev, kai
    When it runs 1 class loop
    Then loop 1 recorded a survey of dev without tasks 14 and 33 and a survey of kai, before its ranking
    And each agent's drawn tasks were played once each, both agents' surveys asked together

  Scenario: B158.9 A later loop copies the survey and plays none
    Given a class spec for dev, kai
    When it runs 2 class loops
    Then loop 2 recorded loop 1's surveys, copied from loop 1's run, and played no survey

  Scenario: B158.10 A survey-only spec records the survey and ends
    Given a class spec for dev, kai that only plays the survey
    When it runs 1 class loop
    Then loop 1 recorded both surveys and ended saying the survey only, with no ranking

  Scenario: B158.11 A named survey is copied, not played
    Given a run that surveyed dev and kai, named "sim-survey"
    And a class spec for dev, kai whose survey is "sim-survey"
    When it runs 1 class loop
    Then loop 1's surveys are those of "sim-survey", and no survey was played

  Scenario: B158.4 A named survey without an agent's survey fails before any survey
    Given a run that surveyed dev only, named "sim-dev-only"
    And a class spec for dev, kai whose survey is "sim-dev-only"
    When it runs 1 class loop, expecting it to fail
    Then it failed saying "sim-dev-only" recorded no survey of kai, and no survey was played

  Scenario: B158.11 A named reference is copied, not played
    Given a run that played the start's configuration ten times as its reference, named "sim-reference"
    And a class spec for dev, kai with three plays and ten reference plays from "sim-reference"
    When it runs 1 class loop
    Then loop 1 recorded the reference of "sim-reference" with its ten plays, and played no reference

  Scenario: B158.3 A named reference of another start fails before the survey
    Given a run that played another configuration ten times as its reference, named "sim-other"
    And a class spec for dev, kai with three plays and ten reference plays from "sim-other"
    When it runs 1 class loop, expecting it to fail
    Then it failed saying "sim-other" was played with another configuration than the start's, and no survey was played

  Scenario: B158.15 With no planner's class, the loop takes the fixed class and runs one step at its layer
    Given a class spec for dev, kai
    When it runs 1 class loop
    Then loop 1 is Dev's and named the fixed class wrong_write over five tasks, two learning and three held out, with two canaries
    And loop 1 ran one step, the context step, and no other

  Scenario: B158.14 A planner's class that passes its checks is the loop's class, at its layer
    Given a planner that names Dev's class "acts on records it did not look up" over tasks 0, 1, 3, 4, 5 at the harness
    And a class spec for dev, kai
    When it runs 1 class loop
    Then loop 1 named the planner's class "acts on records it did not look up" at the harness
    And loop 1 ran one step, the harness step, and no other

  Scenario: B158.14 A planner's class that names too few tasks is discarded for the fixed class
    Given a planner that names Dev's class "acts on records it did not look up" over tasks 0, 1 at the harness
    And a class spec for dev, kai
    When it runs 1 class loop
    Then loop 1 named the fixed class, discarding the planner's because "it names 2 tasks, fewer than 5"

  Scenario: B158.17 Loops take the agents in turn
    Given a class spec for dev, kai
    When it runs 2 class loops
    Then loop 1 is Dev's and loop 2 is Kai's

  Scenario: B158.19 The learners read only the learning tasks, the class as their focus
    Given a class spec for dev, kai
    When it runs 1 class loop
    Then the step's learners read the visits of its two learning tasks only, its focus the class's statement, and were told the change is measured on tasks they have not seen

  Scenario: B158.20 The screen asks at the held-out tasks' failures and the canaries' decisions
    Given a class spec for dev, kai
    When it runs 1 class loop
    Then the step's screen asked at the failure points of its three held-out tasks and at its canaries' decisions, and at no learning task

  Scenario: B158.21 A change that carries to held-out tasks is adopted after its held-out and canary replays
    Given a context change for Dev that fixes its class on every task
    And a class spec for dev, kai with three plays and ten reference plays from "sim-reference"
    And a run that played the start's configuration ten times as its reference, named "sim-reference"
    When it runs 1 class loop
    Then loop 1 replayed its three held-out tasks 6 times a side and its two canaries 4 times a side, in one round
    And the context step was adopted on its held-out replays, and the run after it was checked against the reference

  Scenario: B158.22 A change whose canaries lose more than they win is not adopted
    Given a context change for Dev that fixes its class and breaks the tasks it passed
    And a class spec for dev, kai
    When it runs 1 class loop
    Then the context step was not adopted, its reasons saying its canaries lost more pairs than they won

  Scenario: B158.5 A change that carries its learning tasks' specifics is refused and asked again once
    Given learners for Dev whose first change carries "DFW" and whose second does not
    And a class spec for dev, kai
    When it runs 1 class loop
    Then the context step's first ask was refused as carrying "DFW", and its second ask was told why and screened

  Scenario: B158.5 A second change carrying specifics ends the step, nothing proposed
    Given learners for Dev whose changes always carry "DFW"
    And a class spec for dev, kai
    When it runs 1 class loop
    Then the context step proposed nothing after 2 asks, each refused as carrying "DFW"
