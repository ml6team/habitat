Feature: The strategy's part in each agent's instructions
  The lab agent's strategy is a text with one part an agent. Control sends an agent's part
  with its ask, and the learn service adds it to that agent's instructions under the heading
  "From the lab agent's strategy". With no part an agent's instructions are exactly what they
  were before the strategy existed. The lab agent's own part is in its contract. Design note
  159, "How steps 4 and 5 are built".

  Scenario Outline: B159.97 With no strategy an agent's instructions are byte-identical to its own
    Given an ask for <run> with no strategy
    When that agent's module is built
    Then its instructions are exactly the agent's own

    Examples:
      | run                         |
      | a diagnosis                 |
      | a review                    |
      | a plan                      |
      | a change set                |
      | a change set with no plan   |
      | a loop to track             |

  Scenario Outline: B159.97 A strategy's part is added under its heading, after the agent's own instructions
    Given an ask for <run> with the strategy "Prefer a procedure for a whole task type."
    When that agent's module is built
    Then its instructions are the agent's own, then "From the lab agent's strategy:", then the strategy

    Examples:
      | run                         |
      | a diagnosis                 |
      | a review                    |
      | a plan                      |
      | a change set                |
      | a change set with no plan   |
      | a loop to track             |

  Scenario: B159.97 A strategy of spaces alone adds nothing
    Given an ask for a plan with a strategy of spaces alone
    When that agent's module is built
    Then its instructions are exactly the agent's own

  Scenario: B159.97 The diagnose request takes a strategy and needs none
    Given a diagnose request as control posted it before the strategy existed
    Then it is read with an empty strategy
    And the same request with a strategy keeps it
