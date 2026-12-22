Feature: Simulated people as panels across model families
  Each persona answers through its own person.<persona> role, so personas can run on different
  models. A panel is every persona on a request's route; a unanimous panel gives the verdict, a
  split is recorded as split and never resolved by a vote. At least one member comes from a
  family other than the judges'. Design note 122, amending note 084.

  Scenario: B122.6 A panel entirely in the judges' family is refused
    Given the judges route to the family "gemma"
    And the review desk's panel is "desk_reviewer" and "desk_checker", both on the family "gemma"
    When the workspace loads
    Then it is refused naming the route "review_desk"

  Scenario: B122.6 A route without a family is refused where the rule applies
    Given the judges route to the family "gemma"
    And the persona "desk_reviewer" routes to a model without a family
    When the workspace loads
    Then it is refused naming the role "person.desk_reviewer"

  Scenario: B122.7 A split panel is recorded as split, never voted
    Given a panel of "desk_reviewer" on "qwen" and "desk_checker" on "gemma"
    And people.yaml lets a real person answer on the review desk
    When "desk_reviewer" answers "ok" and "desk_checker" answers "rework"
    Then the request is recorded as split with both verdicts
    And it stays open for a real person

  Scenario: B122.8 A unanimous panel gives the verdict
    Given a panel of "desk_reviewer" on "qwen" and "desk_checker" on "gemma"
    When both answer "rework"
    Then the verdict is "rework"
    And each answer is recorded with its persona's digest

  Scenario: B122.20 A persona whose role is not its own is refused
    Given the persona "desk_reviewer" with the role "person.reviewer"
    When it is read
    Then it is refused naming "desk_reviewer" and "person.reviewer"

  Scenario: B122.21 A profile whose judges declare no family is outside the rule
    Given the judges route to no family
    And the review desk's panel is "desk_reviewer" and "desk_checker", both on the family "gemma"
    When the workspace loads
    Then nothing is refused
