Feature: The environment's processes as the subject, a learning loop per agent, the screen deciding
  Every scenario runs once; the agents are ranked by their located failures, then by their
  seconds a visit; each intervention is measured where it acts, by its screen: wins against
  losses over paired asks, one-sided exact binomial at p < 0.05. Design note 143.

  Scenario: B143.1 A spec over the scenarios that names an agent or a team is refused, naming the field
    Then a layers spec with subject scenarios and agent "gus" is refused naming "agent"
    And a layers spec with subject scenarios and team true is refused naming "team"
    And a layers spec with subject scenarios and no agent loads, its checkpoint on

  Scenario: B143.10 A configuration holds each agent's pieces, and one agent's change names it
    Given a scenarios configuration of gus, jun and dev
    When jun's model option is changed
    Then only jun's pieces differ and the configuration's id changed
    And a configuration without agents keeps the id it had before agents existed

  Scenario: B143.11 Agents are ranked by located failures, then seconds a visit; one that adopted nothing is set aside until its failures change
    Given a run of the processes where jun failed twice, fatima once in 600 seconds and dev once in 900 seconds
    When the agents are ranked with no earlier loop
    Then the order is jun, dev, fatima, then the agents without a failure
    And jun is chosen because it has the most located failures
    When the agents are ranked after a loop for jun that adopted nothing
    Then jun is set aside and dev is chosen
    When the agents are ranked after a loop for jun that adopted nothing from other failures
    Then jun is chosen again

  Scenario: B143.11 When every agent is set aside, none is chosen and the ranking says so
    Given a run of the processes where jun failed twice, fatima once in 600 seconds and dev once in 900 seconds
    When every agent's last loop adopted nothing on these failures
    Then no agent is chosen and the reason says every agent is set aside

  Scenario: B143.13 An intervention is positive when its wins outnumber its losses significantly
    Given a screen of 1 failure point and 3 canaries at 10 asks per arm
    When the candidate is right 9 times of 10 at the failure point against the start's 1, and as right at the canaries
    Then it wins 8 and loses 0, p < 0.05, and it is positive on the quality route
    And it fixed 1 failure point and broke none

  Scenario: B143.13 A candidate that loses as much as it wins is not positive
    Given a screen of 1 failure point and 3 canaries at 10 asks per arm
    When the candidate fixes the failure point 5 times more but is wrong 5 times more at a canary
    Then it is not positive and it broke 1 canary

  Scenario: B143.13 A model or harness intervention as right and significantly faster is positive; context is not
    Given a screen of 1 failure point and 3 canaries at 10 asks per arm
    When the candidate is as right as the start everywhere and faster in every pair
    Then a model intervention is positive on the efficiency route
    And a context intervention is not positive

  Scenario: B143.13 A faster model is not as right when no canary measured it
    Given a screen of 1 failure point and no canary at 10 asks per arm
    When the candidate is never right at the failure point, like the start, and faster in every pair
    Then a model intervention is not positive, saying no canary shows it is as right

  Scenario: B143.25 A candidate significantly worse at its decisions reads worse
    Given a screen of 1 failure point and 3 canaries at 10 asks per arm
    When the candidate is wrong at every canary where the start was right
    Then its verdict reads "worse" and names its p of being worse

  Scenario: B143.25 A candidate neither better nor worse reads no gain, and equal seconds claim no speed
    Given a screen of 1 failure point and 3 canaries at 10 asks per arm
    When the candidate fixes the failure point 5 times more but is wrong 5 times more at a canary
    Then its verdict reads "no gain", and a model's equal seconds do not say "faster"

  Scenario: B143.25 A failure point is fixed only when the change is right in most of its asks
    Given a screen of 1 failure point and 3 canaries at 10 asks per arm
    When the candidate is right 3 times of 10 at the failure point against the start's 1, and as right at the canaries
    Then it fixed no failure point

  Scenario: B143.25 A model with no canary is called faster only when it is
    Given a screen of 1 failure point and no canary at 10 asks per arm
    When the candidate is never right at the failure point, like the start, and as slow in every pair
    Then a model intervention's verdict does not say it is faster

  Scenario: B143.25 A faster model's seconds say faster
    Given a screen of 1 failure point and 3 canaries at 10 asks per arm
    When the candidate is as right as the start everywhere and faster in every pair
    Then a model's verdict says "faster (p"

  Scenario: B143.13 The judge classes a write by the arguments the expected action names
    Given an expected flight change of reservation "M05KNL" to flights HAT110 and HAT172 on 2024-05-24
    Then a call naming the same flights with their routes and prices too is an expected write
    And a call naming the flights in the other order is an expected write
    And a call naming only HAT110 is a wrong write
    And a call naming flight HAT111 instead of HAT110 is a wrong write
    And a call naming an argument the expected action does not is a wrong write

  Scenario: B143.14 A journey that passed and now fails at the agent is a suspected break
    Given a start where the shopping trip passed and the cancelled trip failed at lena
    When the run after it fails the shopping trip at jun and the cancelled trip at lena
    Then the shopping trip's visit is a suspected break for jun and none is for lena

  Scenario: B143.15 Each won failure point is checked against the run that followed
    Given an adopted intervention that won the failure point of the cancelled trip's Shop visit
    When the run after it passes that visit
    Then the check says the prediction held: passed
    And the loop's finding states the failures, each step's counts and the journeys before and after
    And each of the finding's sentences starts with a capital

  Scenario: B144.11 A step whose every failure point no arm answered right is not measurable, never "no gain"
    Given a screen of 2 failure points and 1 canary at 10 asks per arm
    When the start and both candidates are wrong in every ask at both failure points
    Then no verdict of the step is positive and each reads "not measurable at its decisions: no answer at its 2 failure points was right"
    And every verdict of the step names both failure points as not measurable

  Scenario: B144.11 A failure point some arm answered right keeps the step measurable; the other is named
    Given a screen of 2 failure points and 1 canary at 10 asks per arm
    When the second candidate is right at the first failure point and every arm is wrong at the second
    Then every verdict of the step is measurable and names only the second failure point as not measurable
    And the second candidate's verdict reads as the screen measured it

  Scenario: B144.11 One failure point no arm answered reads "point", singular (the context step's, note 155)
    Given a screen of 1 failure point and 3 canaries at 10 asks per arm
    When the start and the candidate are wrong in every ask at the failure point
    Then the context step's verdict reads "not measurable at its decisions: no answer at its 1 failure point was right"

  Scenario: B155.1 The models step judges no point not measurable
    Given a screen of 2 failure points and 1 canary at 10 asks per arm
    When the start and both candidates are wrong in every ask at both failure points
    Then no verdict of the models step is positive and each reads "no option was right at its decisions: no answer at its 2 failure points was right"
    And no verdict of the models step names a point as not measurable

  Scenario: B155.2 A point the start was asked fewer than ten times at is not judged not measurable
    Given a screen of 2 failure points and 1 canary at 5 asks per arm
    When the start and both candidates are wrong in every ask at both failure points
    Then the context step, judging at ten asks of the start, names no point as not measurable

  Scenario: B155.3 The start's top-up counts toward the judgement and not toward the verdict
    Given a screen of 2 failure points and 1 canary at 5 asks per arm
    When the start and both candidates are wrong in every ask at both failure points
    And the start, asked 6 more times at both failure points, is right once at the first
    Then the context step, judging at ten asks of the start, names only the second failure point as not measurable
    And every verdict's wins, losses and asks are those of the 5 asks, the top-up recorded beside them

  Scenario: B155.9 A change adopted on the quality route with no win at a failure point is better at a canary only
    Given a screen of 1 failure point and 3 canaries at 10 asks per arm
    When the candidate is as right as the start at the failure point, once each, and right 10 times at a canary the start was right at 2 times
    Then it is positive on the quality route, at canaries only, and its verdict reads "positive, better at a canary, at no failure point: won 8, lost 0"

  Scenario: B155.10 A change that won at a failure point says nothing of canaries
    Given a screen of 1 failure point and 3 canaries at 10 asks per arm
    When the candidate is right 9 times of 10 at the failure point against the start's 1, and as right at the canaries
    Then it is positive on the quality route and not at canaries only

  Scenario: B144.12 A step that asked no canary adopts nothing, on the quality route too
    Given a screen of 1 failure point and no canary at 10 asks per arm
    When the candidate is right 9 times of 10 at the failure point against the start's 1
    Then it is not positive, and its verdict reads "not adopted: no decision the agent got right to guard"

  Scenario: B144.12 Canaries come from the start first, then the earlier runs latest first, each decision once, at most eight
    Given canary candidates from the start, then the run after loop 2, then the baseline condition
    When the canaries are chosen
    Then the start's come first, its writes before its kept turns, then the run after loop 2's, then the baseline condition's
    And a decision found in two runs is asked once, and no more than 8 are asked

  Scenario Outline: B144.13 A failed prediction says where the visit failed against the point's decision
    Given an adopted intervention that won a failure point at action 8 of the cancelled trip's Shop visit
    When the run after it fails that visit at action <now>
    Then the check says "<where>", at action <now> against 8
    And the check reads "<words>"

    Examples:
      | now | where   | words                                 |
      | 21  | later   | failed later, at action 21; it was 8  |
      | 8   | same    | failed again at action 8              |
      | 3   | earlier | failed earlier, at action 3; it was 8 |

  Scenario: B143.8 The layout's coverage lists each agent's gaps and the tasks the two layouts share
    Given a scenarios layout whose Shop visits exercise cancel_order, modify_order_address and return_items
    And an evaluation layout sharing the Airline's task 15
    When its coverage is computed for gus, jun and lena
    Then jun's gaps are modify_order_items, modify_order_payment and modify_user_address
    And lena's gaps are exchange_items
    And the shared tasks are airline/15

  Scenario: B143.23 A loop is named by its agent and store, a step by its layer
    Then loop 1 for fatima at banking_knowledge reads "Learning loop 1: Fatima, the Bank"
    And the prompt step reads "the context step"
