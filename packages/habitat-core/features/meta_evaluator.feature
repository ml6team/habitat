Feature: The meta-evaluator scores an improver config from history and from probe rounds
  Cheap: a discounted sum of the gate-accepted validation gains of the candidates a config
  produced, read from the registry. Direct: probe rounds on train and validation only,
  scored as validation gain per 100 rollouts and averaged over seeds. Design note 049.

  Scenario: B049.8 A config with no gate decision scores nothing
    Given a run in which the "gepa" seed config produced a candidate that was never gated
    When the cheap score of the seed config is computed
    Then it is 0

  Scenario: B049.8 Accepted gains count, newest first, discounted by 0.9 per step back
    Given a run in which the "gepa" seed config produced candidates gated in order with gains 0.10 accepted, 0.20 rejected, 0.30 accepted
    When the cheap score of the seed config is computed
    Then it is 0.30 plus 0.9 squared times 0.10

  Scenario: B049.8 A hold a person promoted counts as accepted
    Given a run in which the "gepa" seed config produced a candidate held by the gate with gain 0.05 and promoted by a person
    When the cheap score of the seed config is computed
    Then it is 0.05

  Scenario: B049.8 Only the newest twenty decisions count
    Given a run in which the "gepa" seed config produced 21 candidates each accepted with gain 0.10
    When the cheap score of the seed config is computed
    Then it is the sum of 0.10 times 0.9 to the powers 0 to 19

  Scenario: B049.8 Candidates of another config do not count
    Given a run in which another "gepa" config produced a candidate accepted with gain 0.40
    When the cheap score of the seed config is computed
    Then it is 0

  Scenario: B049.6 A probe round's gain is the best candidate's validation rate over the start's
    Given a probe round whose start scored 0.25 and whose best candidate scored 0.75 on validation
    When its gain is read
    Then the gain is 0.5
    And a probe round whose start stayed best gains 0

  Scenario: B049.7 The direct score is the mean over seeds of the gain per 100 rollouts
    Given probe records with gain 0.25 over 10 rollouts and gain 0 over 12 rollouts
    When the direct score is computed
    Then it is 1.25
    And a probe without rollouts scores 0

  Scenario: B049.7 A meta config needs at least two seeds
    When a "meta" config with 1 seed is built
    Then it is refused naming "seeds"

  Scenario: B049.6 A probe round scores candidates on at most the meta config's validation cap
    Then a probe of the seed "gepa" config under the seed "meta" config scores on 3 validation tasks
    And a probe of a "gepa" config with a validation limit of 2 scores on 2
    And a probe under a "meta" config without a cap leaves the "gepa" seed's every task
