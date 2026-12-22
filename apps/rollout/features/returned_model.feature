Feature: Every call's returned model version is on the episode's usage
  The baseline condition's fingerprint holds the model version the provider returned on every
  call (note 119); the rollout records, per role, the versions its calls were answered by.
  The model is a local stand-in. Design note 119.

  Scenario: B119.3 An episode's usage names the model versions the provider returned
    Given a model stand-in that answers as "gemini-3.5-flash-lite-001"
    When an episode runs
    Then each role's usage names the returned model "gemini-3.5-flash-lite-001"

  Scenario: B119.3 A role answered by two versions names both
    Given a model stand-in that answers as "gemini-3.5-flash-lite-001" and then as "gemini-3.5-flash-lite-002"
    When an episode runs
    Then the role's usage names both returned models
