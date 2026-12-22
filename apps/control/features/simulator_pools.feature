Feature: An episode meets the customer simulator its pool drew
  An episode named with a pool member runs the customer simulator on that member's route:
  through the gateway as `customer.<department>@<member>` under the customer role's own key,
  directly on the member's backend and model. Its start records the member. Design note 122
  §2 and "Part 2 as built".

  Scenario: B122.4 A member the profile does not declare is refused and no session opens
    Given the reference workspace on the stub through the gateway
    When retail task 1 plays on the pool member "gamma"
    Then it is refused naming "gamma"
    And no session was opened

  Scenario: B122.4 Through the gateway the customer runs on the member's route under its role's key
    Given the reference workspace on the stub through the gateway
    When retail task 1 plays on the pool member "alpha"
    Then the session's customer model is "openai/customer.retail@alpha" under the key of "customer.retail"
    And the episode's start records the pool member "alpha"

  Scenario: B122.4 Without a member the customer runs on the profile's own route
    Given the reference workspace on the stub through the gateway
    When retail task 1 plays without a pool member
    Then the session's customer model is "openai/customer.retail" under the key of "customer.retail"
    And the episode's start records no pool member

  Scenario: B122.4 Directly the customer runs on the member's backend and model
    Given the reference workspace on the stub, directly
    When retail task 1 plays on the pool member "beta"
    Then the session's customer model is "openai/stub-customer" on the stub's own address
    And the episode's start records the pool member "beta"
