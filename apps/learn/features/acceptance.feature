Feature: Learners keep an equal candidate that is materially cheaper
  Success comes first: a child that scores higher on its minibatch is accepted whatever it
  costs. Between equal scores, cost decides, by a margin the improver config sets; without
  one, acceptance is strict improvement, as every recorded round ran. Among candidates tied
  on validation, the round names the cheapest its best. Costs are the agent's priced spend
  per episode, or its tokens when any episode has no price. No model is called. Design note
  102.

  Scenario: B102.9 A lower score is rejected however cheap
    Given a parent minibatch scoring 2 of 2 at $0.10 an episode
    When a child scoring 1 of 2 at $0.01 an episode is decided with a tie saving of 0.10
    Then it is rejected

  Scenario: B102.9 A higher score is accepted whatever it costs
    Given a parent minibatch scoring 1 of 2 at $0.10 an episode
    When a child scoring 2 of 2 at $0.30 an episode is decided with a tie saving of 0.10
    Then it is accepted

  Scenario Outline: B102.9 An equal score is accepted only when it is cheaper by the margin
    Given a parent minibatch scoring 1 of 2 at $0.10 an episode
    When a child scoring 1 of 2 at $<cost> an episode is decided with a tie saving of 0.10
    Then it is <verdict>

    Examples:
      | cost  | verdict  |
      | 0.085 | accepted |
      | 0.090 | accepted |
      | 0.095 | rejected |
      | 0.100 | rejected |
      | 0.120 | rejected |

  Scenario: B102.9 Without a tie saving, only a higher score is accepted
    Given a parent minibatch scoring 1 of 2 at $0.10 an episode
    When a child scoring 1 of 2 at $0.05 an episode is decided with no tie saving
    Then it is rejected

  Scenario: B102.9 Episodes without a price compare by tokens
    Given a parent minibatch scoring 1 of 2 with 20,000 tokens an episode and no price
    When a child scoring 1 of 2 with 17,000 tokens an episode and no price is decided with a tie saving of 0.10
    Then it is accepted

  Scenario: B102.9 When one side has an unpriced episode, both compare by tokens
    Given a parent minibatch scoring 1 of 2 at $0.10 an episode with 20,000 tokens
    When a child scoring 1 of 2 with one unpriced episode and 19,500 tokens an episode is decided with a tie saving of 0.10
    Then it is rejected

  Scenario: B102.10 A tie on validation goes to the cheaper candidate
    Given round candidates with validation scores 0.5, 0.5 and 0.5 at mean costs $0.12, $0.09 and $0.09
    When the round names its best
    Then it is the second candidate

  Scenario: B102.10 A higher validation score beats a cheaper one
    Given round candidates with validation scores 0.5 and 0.6 at mean costs $0.05 and $0.20
    When the round names its best
    Then it is the second candidate

  Scenario: B102.11 A minibatch that passes is reflected on, not skipped
    Given a scripted job API on which every episode passes
    And a context round with a budget of 10, a minibatch of 2 and 1 validation task
    When the round runs
    Then the reflection model was asked for a proposal in every iteration
