Feature: The learn service states the harness contract it holds
  Control compares the digest before a loop of the harness plays anything, so a learn service
  built from another `habitat_core` is found at once and not after two loops. Design note
  159, "Control and learn hold the same harness contract".

  Scenario: B159.116 The health answer states the digest
    Given the learn service
    When "/harness/contract" is asked
    Then it answers 200 with the digest of the harness contract as "harness_contract"
    And "/healthz" answers with its name and version alone

  Scenario: B159.117 The checked-out contract is the recorded one
    Given the recorded digest of the harness contract
    Then the digest of the checked-out contract equals it, or the failure says to record it and rebuild control and learn
