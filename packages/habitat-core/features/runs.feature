Feature: Run cards say what each run in the data volume is and what it found
  The Overview opens with the workspace's experiment runs (note 055, amendment of 21 Oct
  2026). A run's card is a pure projection of its own log: its kind is read from the log
  first and from its id only when the log says nothing, its episodes are the log's graded
  episodes, and an experiment's card carries its own report's arms. Design note 055.

  Scenario Outline: B055.12 A run's kind is read from its log first, then from its id
    Given a run "<run>" whose log holds <events>
    And the baselines log holds version 1 of "retail"
    When its card is projected
    Then its kind is "<kind>"

    Examples:
      | run                     | events                                | kind       |
      | dev-fast-20261021T0900  | a layer experiment's plan             | experiment |
      | cmp-s0-context          | a comparison's registration           | comparison |
      | exp-frontier-s0         | a configuration frontier registration | frontier   |
      | baseline-retail-v9      | graded episodes                       | run        |
      | baseline-retail-v1      | graded episodes                       | baseline   |
      | dev-fast-20261021T0900  | graded episodes                       | dev        |
      | town-day-1              | a day start                           | floor      |
      | anything                | graded episodes                       | run        |

  Scenario: B055.12 A card counts the log's graded episodes and their passes
    Given a run "dev-fast-20261021T0900" whose log holds 3 graded episodes, 2 of them passed
    When its card is projected
    Then it shows 3 episodes and 2 passed
    And its profile, start, last change and number of events are the log's

  Scenario: B055.13 A layer experiment's card carries its report's arms, spend and stop
    Given a finished layer experiment's log
    When its card is projected
    Then its arms are the report's baseline and final arms
    And its spend and stop are the report's

  Scenario: B055.13 A comparison's card names its pinned baseline and each layer's decision
    Given a comparison's log in which the prompt layer stopped
    When its card is projected
    Then its baseline is version 1 of "retail"
    And it shows the prompt layer's decision

  Scenario Outline: B055.12 A card names the environments its run is for
    Given <run>
    When its card is projected
    Then its departments are "<departments>"

    Examples:
      | run                                                         | departments |
      | a finished layer experiment's log                           | retail      |
      | a comparison's log in which the prompt layer stopped        | retail      |
      | a run "dev-x" whose log holds episodes in telecom then retail | telecom,retail |

  Scenario: B055.19 A card carries the run's scorecard, for the whole run and per environment
    Given a run "dev-x" whose log holds episodes in telecom then retail
    When its card is projected
    Then its scorecard is the log's environment scorecard
    And its scorecards per environment are the log's department scorecards

  Scenario: B055.23 The judges' scores are reported per agent configuration
    Given a run whose episodes ran under two configurations of "ava", only the first judged
    And a judge's score for an episode the log never started
    When its judged configurations are projected
    Then there are 2 configurations of "ava", in the order they first ran
    And the first has 2 episodes, completion 0.75 over 2 and quality 0.5 over 1
    And the second has 1 episode and is not judged

  Scenario: B055.26 A card carries each unit the run played: agents, conversations, turns and tool calls
    Given a run whose episodes played retail with two agents and airline with one, a journey's visits among them, one retail episode recorded before turns were counted
    When its card is projected
    Then its units are retail then airline
    And retail names its two agents, three episodes, two passes, and the turns and tool calls of the two episodes that recorded them
    And airline names its agent, one episode and the journey it was a visit of
