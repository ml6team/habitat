Feature: Round results keep their hash when the scorecard's measures are added
  `CandidateEvaluated` and `TaskScore` gain optional fields, omitted when unset, so a
  recorded evaluation hashes as it did. Design note 082.

  Scenario: B082.11 An evaluation recorded before the measures keeps its hash
    Given a CandidateEvaluated envelope recorded before note 082
    When it is loaded and its hash recomputed
    Then the hash is unchanged

  Scenario: B082.11 Measures and a variant appear in the payload only when set
    Given a CandidateEvaluated with completion 0.8 and a task score on variant "sha256:v1"
    When it is dumped
    Then the payload holds "completion" and the task score holds "environment"
    And a CandidateEvaluated without measures holds neither
