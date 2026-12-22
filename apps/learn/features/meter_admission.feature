Feature: A learner asks the meter before every reflection call
  Before each call of its reflection model, the learner asks the round's job API to admit it,
  with the prompt's estimated input, the call's maximum output and its own count of what the
  round's reflection used so far. A refusal, or a spent gateway budget, stops the round
  cleanly with the candidates of its finished iterations. The job API is scripted and the
  reflection model a stand-in: no model is called. Design note 103.

  Scenario: B103.4 A refused reflection call is never made, and the round stops cleanly
    Given a scripted job API that refuses reflection calls with 409 "meter" from the 3rd on
    And a context round with a budget of 30, a minibatch of 2 and 1 validation task
    When the round runs
    Then the reflection model answered 2 calls
    And the learner exits 0 with its result stopped for "meter"
    And its candidates are those of the iterations that finished before the refusal

  Scenario: B103.4 Each admission request carries the call's size and the round's count so far
    Given a scripted job API that admits every reflection call
    And a reflection model that reports 1,000 input and 200 output tokens per call
    And a context round with a budget of 20, a minibatch of 2 and 1 validation task
    When the round runs
    Then every admission request named the reflection role, an input estimate and a maximum output
    And the third request reported 2,000 input and 400 output tokens used so far

  Scenario: B103.5 A spent gateway budget on reflection stops the round cleanly
    Given a reflection model whose third call the gateway answers 429 with the budget marker
    And a context round with a budget of 30, a minibatch of 2 and 1 validation task
    When the round runs
    Then the call was not retried
    And the learner exits 0 with its result stopped for "gateway_budget"

  Scenario: B103.5 A harness round stops on a spent gateway budget too
    Given a reflection model whose second call the gateway answers 429 with the budget marker
    And a harness round with a budget of 30, a minibatch of 2 and 1 validation task
    When the round runs
    Then the learner exits 0 with its result stopped for "gateway_budget"
