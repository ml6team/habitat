Feature: A person approves or refuses an adapter version at their desk
  A proposal reaches a person with its report. Their decision is an event in the
  environment's record, by a person, with a reason, for this environment only.
  Design note 163 §8.

  Scenario: B163.32 Approving a proposal records the person, the digest and the environment
    Given an adapter version proposed in the environment "habitat_export"
    When a person approves it with the reason "read the report and five cases"
    Then AdapterApproved records the person, the digest, the environment and the reason
    And the adapters list shows the version approved

  Scenario: Approving a version nobody proposed is refused
    Given no proposal
    When a person approves the digest "sha256:feed"
    Then it is refused: the version was not proposed
    And nothing is recorded

  Scenario: Only a person approves or refuses
    Given an adapter version proposed in the environment "habitat_export"
    Then AdapterApproved and AdapterRefused may be recorded by a person only

  Scenario: Refusing a proposal records the reason
    Given an adapter version proposed in the environment "habitat_export"
    When a person refuses it with the reason "drops tool results"
    Then AdapterRefused records the person, the digest and the reason
    And the adapters list shows the version refused
