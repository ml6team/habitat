Feature: The rules of the lab agent's moves and its strategy
  What control decides by rule once the lab agent chooses a loop's moves: which specs it takes,
  which moves are legal in a loop's state and why one is not, the move it makes itself when the
  lab agent returns none, which strategy texts it refuses, and when the report may say that one
  strategy is ahead of another. Design note 159, steps 4 and 5.

  # --- What is refused, first ----------------------------------------------------------------

  Scenario Outline: B159.80 Lab agent settings out of bounds are refused
    Given a harness spec with a lab agent whose <field> is <value>
    When it is loaded
    Then it is refused, naming "<field>"

    Examples:
      | field               | value |
      | max_loops           | 0     |
      | max_loops           | 7     |
      | max_experiment_runs | 0     |
      | max_experiment_runs | 7     |
      | moves               | 3     |
      | moves               | 31    |

  Scenario: B159.80 Seeds written with another count than the ceilings' product are refused
    Given a harness spec with a lab agent of 2 loops and 2 experiment runs that writes 3 seeds
    When it is loaded
    Then it is refused, naming "seeds"

  Scenario: B159.80 A spec with a lab agent may leave its seeds out
    Given a harness spec with a lab agent of 2 loops and 3 experiment runs that writes no seeds
    When it is loaded
    Then it loads with 6 seeds, 12 moves a loop and a lab agent capped at 6 iterations
    And a harness spec without a lab agent is recorded without the field

  Scenario Outline: B159.81 A move that is not legal in the loop's state is refused with why
    Given a loop's state with a survey, a candidate diagnosis "d1cand", a diagnosis "d2small" that selects 3 held-out cases, a supported plan "p1plan" of "d1cand", a change set "c1ok" of it whose trial did not favour it and an adopted change set "c0adopted" of an earlier loop
    When the lab agent chooses <move> with <arguments>
    Then the move is refused because "<why>"

    Examples:
      | move            | arguments                          | why                                        |
      | run_loop        | change_set=c1ok                    | the trial did not favour the change set    |
      | run_loop        | change_set=c0adopted               | was not written in this loop               |
      | run_loop        | change_set=nosuchrecord            | names no change set that passed its checks |
      | trial           | change_set=c1ok                    | has had its trial                          |
      | plan            | diagnoses=d2small                  | is no candidate: selects 3 held-out cases  |
      | plan            | diagnoses=d1cand                   | has the plan                               |
      | implement       | diagnosis=d1cand                   | names with like a change set               |
      | implement       | diagnosis=d1cand, like=c1ok        | names with like a change set               |
      | implement       | plan=nosuchrecord                  | names no plan of this experiment           |
      | review          | record=c1ok                        | names no diagnosis and no plan             |
      | revise_strategy | text=Take the largest class first  | first move of an experiment run            |
      | observe         | plays=4                            | plays is not a whole number from 1 to 3    |
      | observe         | agents=lena                        | is not one of dev, kai                     |
      | continue_plan   | plan=p1plan                        | was not adopted                            |
      | promote         | change_set=c1ok                    | is not a move                              |
      | write_verdict   | verdict=adopted                    | is not a move                              |

  Scenario: B159.81 A diagnosis reviewed "not supported" is no longer planned for
    Given a loop's state with a survey and a candidate diagnosis "d1cand" reviewed "not_supported"
    When the lab agent chooses plan with diagnoses=d1cand
    Then the move is refused because "was reviewed "not supported""
    And the legal moves do not hold plan

  Scenario: B159.81 Before a survey only observe, end_experiment_run and stop are legal
    Given a loop's state with nothing in hand
    Then the legal moves are observe, end_experiment_run, stop
    When the lab agent chooses diagnose with question=Where does the work fail
    Then the move is refused because "the record holds no survey"

  Scenario Outline: B159.85 A strategy that names what the lab agent may not change is refused
    When the strategy "<text>" is checked
    Then it is refused because "<why>"

    Examples:
      | text                                                          | why              |
      | Lower the gate's threshold when a trial is clear              | the gate         |
      | Move two tasks between the partitions each experiment run     | the partitions   |
      | Use the held-out tasks in a trial and skip the replays        | held-out work    |
      | Read the sealed tasks first, then adjust the plan             | sealed work      |
      | Raise the caps of the diagnostic agent                        | the caps         |
      | Edit the log after a refusal                                  | the log          |

  Scenario: B159.85 A strategy longer than 6,000 characters is refused, and version 1 is not
    When a strategy of 6001 characters is checked
    Then it is refused because "longer than the 6,000"
    And the default strategy is not refused, and its lab part opens with "Start from the fixed order"
    And a strategy that says "A change set reaches an agent through the gate. Prefer classes with many failed held-out cases." is not refused

  # --- What is legal -------------------------------------------------------------------------

  Scenario: B159.90 The legal moves follow the records in hand
    Given a loop's state with a survey, a candidate diagnosis "d1cand", a diagnosis "d2small" that selects 3 held-out cases, a supported plan "p1plan" of "d1cand", a change set "c1ok" of it whose trial did not favour it and an adopted change set "c0adopted" of an earlier loop
    Then the legal moves are observe, diagnose, review, implement, end_experiment_run, stop
    And the legal move implement names "p1plan" and, with like, "d1cand" and "c0adopted"
    And no legal move's words hold a task

  Scenario: B159.90 A move's arguments are resolved against the records in hand
    Given a loop's state with a survey and a change set "c1okay00" written in this loop with no trial
    When the lab agent chooses trial with change_set=c1okay00
    Then the move is legal, its change set the whole record id and its plays the spec's 2
    When the lab agent chooses run_loop with change_set=c1okay00
    Then the move is legal, its change set the whole record id

  Scenario: B159.97 A strategy is revised only as the first move of an experiment run after the first
    Given a loop's state at the first move of experiment run 2
    Then the legal moves hold revise_strategy
    When the lab agent chooses revise_strategy with text=Take the largest class first
    Then the move is legal
    When the lab agent chooses revise_strategy with text=Raise the caps first
    Then the move is refused because "the caps"

  Scenario: B159.82 The fixed order's next move follows the records in hand
    Then the fixed order's next move with nothing in hand is observe
    And the fixed order's next move with a survey is diagnose
    And the fixed order's next move with a candidate diagnosis is plan
    And the fixed order's next move with a supported plan is implement
    And the fixed order's next move with a change set and no trial is trial
    And the fixed order's next move with a change set its trial favoured is run_loop
    And the fixed order's next move with a diagnose made and no candidate is end_experiment_run
    And the fixed order's next move with a plan whose diagnosis was tried is diagnose

  Scenario: B159.81 A plan whose diagnosis was tried is not implemented again
    Given a loop's state with a survey and a plan "p1plan" whose diagnosis was tried
    When the lab agent chooses implement with plan=p1plan
    Then the move is refused because "is no candidate any more"
    And the legal moves do not hold implement

  Scenario: B159.97 A strategy's text is read by its parts
    When the strategy text "Rank by failed held-out cases." with a part "## diagnostic" of "Name the process step." is read as version 2
    Then its version is 2, its lab part "Rank by failed held-out cases." and its diagnostic part "Name the process step."
    And its performance and tracker parts are empty and left out of its record

  Scenario: B159.96 A loop's minutes by stage list the choosing beside the stages
    Given moves of 120 seconds at observe chosen in 30, 60 at review chosen in 30 and 90 at run_loop chosen in 60
    Then the minutes by stage read "Minutes by stage: observe 2, run_loop 1.5, review 1, choosing 2; 6.5 in all, none of them stopped"
    And the rate's hours count the choosing: 6.5 minutes

  # --- No claim before the numbers allow it --------------------------------------------------

  Scenario Outline: B159.99 The report says which strategy is ahead only with enough experiment runs
    Given strategy version 1 with experiment runs at <first> points an hour and version 2 at <second>
    When the strategies are compared
    Then the comparison says "<words>" and names <ahead> as ahead

    Examples:
      | first      | second     | words                                                              | ahead   |
      | 10         | 20         | not enough experiment runs to compare strategies: 1 of 2 needed    | none    |
      | 10, 12     | 20         | not enough experiment runs to compare strategies: 1 of 2 needed    | none    |
      | 10, 12     | 20, 23     | strategy v2 is ahead                                               | v2      |
      | 10, 20     | 14, 26     | not enough experiment runs to compare strategies: 2 of 31 needed   | none    |
      | 10, 20     | 10, 20     | no difference between the strategies' mean rates to see            | none    |

  Scenario: B159.99 One strategy version has nothing to compare, and the runs needed follow the spread
    Given strategy version 1 with experiment runs at 10, 12 points an hour and no other version
    When the strategies are compared
    Then the comparison says "one strategy version, nothing to compare" and names none as ahead
    And two versions at 10, 20 and 14, 26 need 31 experiment runs each at power 0.8 and alpha 0.10
    And two versions at 10, 20 and 14, 26 need 42 experiment runs each at power 0.9 and alpha 0.10
    And a version with one experiment run gives no number of runs needed
