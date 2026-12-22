Feature: The rules of a learning loop of the harness
  What control decides by rule in a loop of the harness: which specs it takes, which diagnoses
  are candidates and in what order, a class's held-out draw and replays, a trial's verdict, the
  checks of a change set, and the rate of verified learning. Design note 159, step 3.

  Scenario Outline: B159.50 A harness spec that is not a chained scenarios spec with a lab runner is refused
    Given a harness spec for <agents> that is <shape>
    When it is loaded
    Then it is refused, naming "<field>"

    Examples:
      | agents   | shape              | field      |
      | dev, kai | not on scenarios   | subject    |
      | dev, kai | not chained        | chain      |
      | dev, kai | without lab runner | lab_runner |
      | dev, dev | plain              | harness    |
      | dev, kai | with classes       | classes    |
      | dev, kai | with models        | harness    |

  Scenario Outline: B159.50 Harness settings out of bounds are refused
    Given a harness spec for dev, kai whose <field> is <value>
    When it is loaded
    Then it is refused, naming "<name>"

    Examples:
      | field              | value | name       |
      | survey             | 3     | survey     |
      | survey             | 61    | survey     |
      | trial.tasks        | 0     | tasks      |
      | trial.tasks        | 7     | tasks      |
      | trial.plays        | 5     | plays      |
      | held_out.tasks     | 1     | tasks      |
      | held_out.tasks     | 13    | tasks      |
      | held_out.replays   | 1     | replays    |
      | held_out.replays   | 21    | replays    |
      | held_out.pairs     | 61    | pairs      |
      | diagnostic.tokens  | 0     | tokens     |
      | tracker.iterations | 0     | iterations |

  Scenario: B159.50 The recommended harness settings load, and the spec's record omits an unset harness
    Given a harness spec for dev, kai that is plain
    When it is loaded
    Then it loads with a survey of 24, a trial of 3 tasks and 2 plays, 6 held-out tasks at 3 replays and 18 pairs
    And a spec without a harness is recorded without the field

  Scenario: B159.51 A diagnosis that cannot be tried is left out with why
    Given the agents dev at the airline and kai at the telecom, with the context and the harness layers
    And Dev's survey failed tasks 0, 1, 3, 4 and passed 10
    And a diagnosis "small" of dev with lever context selecting learning tasks 0, 3 and held-out tasks 1
    And a diagnosis "process" of dev with lever process selecting learning tasks 0, 3 and held-out tasks 1, 4
    And a diagnosis "other" of lena with lever context selecting learning tasks 0, 3 and held-out tasks 1, 4
    And a diagnosis "passed" of dev with lever context selecting learning tasks 10 and held-out tasks 1, 4
    And a diagnosis "tried" of dev with lever harness selecting learning tasks 0, 3 and held-out tasks 1, 4, tried in loop 1
    When the candidates are chosen
    Then there is no candidate
    And "small" is left out because "selects 3 held-out cases"
    And "process" is left out because "its lever, the process, has no surface"
    And "other" is left out because "is not one the spec names"
    And "passed" is left out because "no failed learning task"
    And "tried" is left out because "tried in learning loop 1"

  Scenario: B159.63 Candidates are ranked by the failed held-out cases they select
    Given the agents dev at the airline and kai at the telecom, with the context and the harness layers
    And Dev's survey failed tasks 0, 1, 3, 4 and passed 10
    And Kai's survey failed tasks t1, t2, t3, t4, t5 and passed t7
    And a diagnosis "two" of dev with lever harness selecting learning tasks 0, 3 and held-out tasks 1, 4
    And a diagnosis "three" of kai with lever context selecting learning tasks t1, t3 and held-out tasks t2, t4, t5
    When the candidates are chosen
    Then the candidates are "three", "two"
    And the first candidate is kai's at the prompt layer, with learning tasks t1, t3 and held-out tasks t2, t4, t5

  Scenario Outline: B167.1 Under the evidence protocol candidates are ranked by failed work on the source, not by held-out cases
    Given the agents dev at the airline and kai at the telecom, with the context and the harness layers
    And Dev's survey failed tasks 0, 1, 3, 4 and passed 10
    And Kai's survey failed tasks t1, t2, t3, t4, t5 and passed t7
    And a diagnosis "wide" of dev with lever harness selecting learning tasks 0, 1, 3 and held-out tasks 4, 10
    And a diagnosis "replayed" of kai with lever context selecting learning tasks t1 and held-out tasks t2, t3, t4, t5
    When the candidates are chosen <how>
    Then the candidates are <order>

    Examples:
      | how           | order              |
      | as before     | "replayed", "wide" |
      | by the source | "wide", "replayed" |

  Scenario: B159.63 The held-out draw is at most the spec's tasks, the same for a seed and a loop
    Given held-out tasks a, b, c, d, e, f, g, h
    When 6 are drawn for seed 0 and loop 2
    Then 6 of them are drawn, the same when drawn again and another draw for loop 3
    And 3 held-out tasks at 3 replays and 18 pairs are replayed 6 times a side
    And 8 held-out tasks at 3 replays and 18 pairs are replayed 3 times a side

  Scenario Outline: B159.55 B159.67 A trial favours a change set that passed more plays
    Given a trial that passed <with> of 6 plays with the change and <without> of 6 without
    Then the trial's verdict is "<words>" and the change set <goes>

    Examples:
      | with | without | words                                                              | goes         |
      | 4    | 1       | at its trial: passed 4 of 6 with the change, 1 of 6 without          | goes on      |
      | 2    | 3       | refused at its trial: passed 2 of 6 with the change, 3 of 6 without  | does not go on |
      | 3    | 3       | refused at its trial: passed 3 of 6 with the change, 3 of 6 without  | does not go on |

  Scenario: B159.54 A change set is refused for each thing wrong with it
    Given a change set of lena on the surfaces playbook, curriculum with the line "+ rebook SYN7X at once"
    When control checks it for dev on the surfaces playbook, settings with the leak list SYN7X
    Then it is refused because "it changes lena, not the diagnosis's dev"
    And it is refused because "its surface curriculum does not exist in this run"
    And it is refused because "SYN7X"

  Scenario: B159.54 A change set that holds no change is refused, and a sound one is not
    Then a change set of dev with no change is refused because "it holds no change"
    And a change set of dev on the playbook with the line "+ look the record up first" is not refused

  Scenario: B159.72 B159.107 The rate counts the gain of adopted loops over the working time of all loops
    Given a loop of 30 minutes and 400000 tokens that adopted a change with a gain of 40 points
    And a loop of 30 minutes and 600000 tokens that was refused at its trial
    And a loop of 60 minutes and 0 tokens that chose no diagnosis
    When the rate is computed
    Then the gain is 40 points in 2 hours, 20 an hour and 40 a million tokens
    And the hit rate is 1 of 3 loops
    And the rate's words lead with "verified gain 20 points an hour on held-out cases"

  Scenario: B159.72 B159.108 A loop's minutes by stage are listed in the fixed order
    Given moves of 120 seconds at observe, 30 at diagnose and 90 at trial
    Then the minutes by stage read "Minutes by stage: observe 2, diagnose 0.5, trial 1.5; 4 in all, none of them stopped"
