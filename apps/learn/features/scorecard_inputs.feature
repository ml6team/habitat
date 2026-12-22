Feature: The learners read the scorecard on train episodes
  Each learner reads success, the judges' completion and quality with their feedback, the
  episode's tokens, seconds and interventions, and people's review notes, on train
  episodes only. The score GEPA climbs stays the training reward; the judges' scores are
  objectives beside it. Design note 082.

  Scenario: B082.4 A train record's feedback holds the judges, the cost and the people's notes
    Given a train job on task "1" with completion 0.5 "The customer was not told." and quality 0.8, 1200 input, 800 cached and 90 output tokens, 42 seconds, an argument repair and a real person's note "Ask for the order id first."
    When the reflective dataset is built for "resolve"
    Then the record's feedback holds "Task completion 0.5: The customer was not told."
    And it holds "Work quality 0.8"
    And it holds the tokens split, the seconds and the interventions
    And it holds "rework by a person: Ask for the order id first."

  Scenario: B082.4 An unscored judge is shown as unscored with its reason
    Given a train job on task "1" whose quality judge is unscored because "no JSON object"
    When the reflective dataset is built for "resolve"
    Then the record's feedback holds "Work quality: not scored (no JSON object)"

  Scenario: B082.1 Validation side information holds no judge feedback or notes
    Given the seed profile of "ava" and the default envelope
    And a job API whose results carry judges' feedback and review notes
    When the seed is evaluated on train task "1" and validation task "7"
    Then the validation task's side information holds no judge feedback, note or measure

  Scenario: B082.5 GEPA receives the judges' scores as objectives and climbs the reward
    Given jobs on train task "1" with reward 1 and completion 0.5, and on task "2" with reward 0 and no judge score
    When the adapter evaluates them
    Then the scores are 1.0 and 0.0
    And the objective scores are success 1.0, completion 0.5 and success 0.0

  Scenario: B082.5 A round with judges runs on the real engine with the hybrid frontier
    Given a scripted job API whose results carry the judges' scores
    And a reflection model that proposes the order-id instruction
    When a context round runs with a budget of 8
    Then the round's candidates are returned with the seed as candidate 0

  Scenario: B082.6 The harness learner's side information and objective read the scorecard
    Given the seed profile of "ava" and the default envelope
    And a job API whose results carry judges' feedback and review notes
    When the seed is evaluated on train task "1" and validation task "7"
    Then the train task's side information holds the judges' feedback, the tokens split, the seconds and the notes
    And its scores hold success, completion and quality
    And the objective built with the gate's limits names tokens per resolved task, the limit and handoffs

  Scenario: B082.6 An objective built with no limit on tokens names none
    When the objective is built with the gate's limits and no limit on tokens
    Then it names seconds per resolved task and handing customers to a person, and no token limit
