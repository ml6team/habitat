Feature: A learner never starts an iteration it cannot finish, and stops without scoring a failure
  A round reserves the worst case of a whole iteration before it starts one: the parent's
  minibatch, the child's minibatch and the child's validation. When control refuses an
  episode all the same, the learner returns what its finished iterations found. A failure of
  the infrastructure, or a defect, ends the attempt and is never scored. The job API is
  scripted and the reflection model a stand-in: no model is called. Design note 102.

  Scenario: B102.5 A refused learner returns the candidates of its finished iterations
    Given a scripted job API that refuses with 409 "allowance_spent" from its 7th episode on
    And a context round with a budget of 20, a minibatch of 2 and 1 validation task
    When the round runs
    Then the learner exits 0
    And its result says it stopped for "allowance"
    And its candidates are those of the iterations that finished before the 7th episode

  Scenario: B102.5 A refused harness learner returns its finished iterations too
    Given a scripted job API that refuses with 409 "allowance_spent" from its 7th episode on
    And a harness round with a budget of 20, a minibatch of 2 and 1 validation task
    When the round runs
    Then the learner exits 0
    And its result says it stopped for "allowance"

  Scenario: B102.3 A learner whose job API answers 503 exits 75 without scoring the episode
    Given a scripted job API that answers 503 on its 3rd episode
    And a context round with a budget of 20, a minibatch of 2 and 1 validation task
    When the round runs
    Then the learner exits 75
    And no episode was scored for the 503

  Scenario: B102.4 A learner whose job API answers 500 exits 70 without scoring the episode
    Given a scripted job API that answers 500 on its 3rd episode
    And a harness round with a budget of 20, a minibatch of 2 and 1 validation task
    When the round runs
    Then the learner exits 70
    And no episode was scored for the 500

  Scenario Outline: B102.8 A round's episodes never pass its budget
    Given a scripted job API that passes episodes at random with seed <seed> and enforces an allowance of <budget>
    And a <kind> round with a budget of <budget>, a minibatch of <minibatch> and <validation> validation tasks
    When the round runs
    Then the job API ran at most <budget> episodes
    And it never answered 409

    Examples:
      | kind    | seed | budget | minibatch | validation |
      | context | 0    | 10     | 2         | 1          |
      | context | 1    | 10     | 2         | 3          |
      | context | 2    | 17     | 3         | 2          |
      | harness | 3    | 10     | 2         | 1          |
      | harness | 4    | 23     | 2         | 4          |

  Scenario: B102.8 At the lab's smallest round, the budget buys one or two iterations
    Given a scripted job API that passes episodes at random with seed 0 and enforces an allowance of 10
    And a context round with a budget of 10, a minibatch of 2 and 1 validation task
    When the round runs
    Then it ran 1 or 2 iterations
