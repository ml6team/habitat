Feature: Three environment searches compete at equal budget
  EnvHarness's designer loop and AB-MCTS share the same operators and the same evaluation; a
  learnability bandit draws from what they produced. Unsolvable variants cost no rollout.
  Design note 027.

  Background:
    Given a department with train task "t1" and a frozen agent that passes it 4 times in 4 on the base
    And a scripted designer whose first proposal blocks every cancel and whose revisions block every second cancel

  Scenario: B027.2 An unsolvable variant scores nothing and costs no rollout
    Given the grader finds the first proposal unsolvable
    When the designer arm searches with a budget of 8 rollouts and 4 designer calls
    Then the first proposal scores 0 and is recorded as unsolvable
    And no rollout ran on it

  Scenario: B027.5 No arm spends more than its budget
    When each arm searches with a budget of 8 rollouts and 4 designer calls at 4 rollouts per evaluation
    Then no arm ran more than 8 rollouts or made more than 4 designer calls

  Scenario: B027.8 Arms on one seed share the baseline and the rollout seeds
    When the designer and AB-MCTS arms search on seed 0
    Then the baseline ran once
    And every evaluation used rollout seeds 0 to 3

  Scenario: B027.10 The bandit draws only from the other arms' variants and never calls the designer
    Given the designer and AB-MCTS arms searched on seed 0
    When the bandit arm searches on seed 0 with a budget of 8 rollouts
    Then it made no designer call
    And every variant it evaluated was produced by the other arms

  Scenario: B027.11 A designer reply that is not a candidate costs a call and nothing else
    Given the designer replies without a tool call
    When the AB-MCTS arm searches with a budget of 8 rollouts and 2 designer calls
    Then it made 2 designer calls
    And no rollout ran

  Scenario: B027.13 The curriculum holds only variants in the band
    Given scripted rollouts that pass 4 of 4 on the first proposal and 2 of 4 on its revision
    When the designer arm searches with a budget of 8 rollouts and 4 designer calls
    Then the curriculum holds the revision only

  Scenario: B027.14 AB-MCTS expands the same tree from the same seed
    When the AB-MCTS arm searches twice on seed 3 with scripted rollouts
    Then both searches expanded the same tree

  Scenario: B082.8 Rollouts carry the judges' scores to the designer; the score stays learnability
    Given scripted rollouts whose jobs carry completion 0.5 "Renewal not confirmed." and quality 1.0 on the first proposal
    When the designer arm searches with a budget of 8 rollouts and 4 designer calls
    Then every rollout digest of the first proposal carries completion 0.5, quality 1.0 and the feedback
    And the designer's traces of the first proposal carry the judges' feedback
    And the first proposal's score is its learnability

  Scenario: B144.32 Asked for the nearest, a search without a variant in its band proposes its usable variant nearest the band
    Given scripted rollouts that pass 4 of 4 on the first proposal and 4 of 4 on its revision
    When the designer arm searches with a budget of 8 rollouts and 4 designer calls, asking for the nearest variant outside the band
    Then the curriculum holds the usable variant nearest the band, said to lie outside it

  Scenario: B144.32 Not asked for the nearest, a search without a variant in its band proposes none
    Given scripted rollouts that pass 4 of 4 on the first proposal and 4 of 4 on its revision
    When the designer arm searches with a budget of 8 rollouts and 4 designer calls
    Then the curriculum is empty and not said to lie outside the band

  Scenario: B144.32 Asked for the nearest, a search with a variant in its band keeps it as before
    Given scripted rollouts that pass 4 of 4 on the first proposal and 2 of 4 on its revision
    When the designer arm searches with a budget of 8 rollouts and 4 designer calls, asking for the nearest variant outside the band
    Then the curriculum holds the revision only, not said to lie outside the band
