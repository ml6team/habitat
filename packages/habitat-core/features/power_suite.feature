Feature: The power of a held-out design, before it is played
  A change lifts its class's tasks from 30% to 60% and leaves the others alone. A held-out
  design draws groups, a share of them where the class applies, plays each a number of times a
  side, and reads the one-sided sign test over the untied groups, a tie being an equal value.
  Seeded emulation, no model and no record. Design note 176, part 1a.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B176.1 With no effect no design claims more often than its line
    When the power suite plays 4000 runs of every design
    Then with no effect every design claims at most 10% of the time at note 166's line
    And with no effect every design claims at most 3.52% of the time at the registered line of 12 groups
    And with no effect every design claims at most 5% of the time at the registered threshold of its own size

  Scenario Outline: B176.2 A design that cannot be read is refused when it is built
    When a held-out design is built with <field> <value>
    Then the design is refused

    Examples:
      | field          | value |
      | groups         | 0     |
      | plays a side   | 0     |
      | eligible share | 1.5   |
      | levels         | 1     |
      | coupling       | -0.1  |

  Scenario: B176.3 A tie is an equal value
    Then a group whose arms total 2 and 2 over its plays is tied
    And a group whose arms total 3 and 2 over its plays is won
    And a group whose arms total 0 and 1 over its plays is lost

  Scenario: B176.3 An objective whose parts always move together reads as pass or fail
    When the power suite plays 4000 runs of "eligible draw from the pool, 24 groups" as pass or fail and with a 5-value objective whose parts always move together
    Then both read the same detection at every line

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B176.4 The 18 Dec plan's table is reproduced
    When the power suite plays 4000 runs of every design
    Then detection is within 4 points of the plan's:
      | design                                    | note 166 | registered |
      | today: confirmation, agent-wide draw      | 7        | 4          |
      | today: a class's look, survey-selected    | 8        | 1          |
      | eligible draw, 12 groups                  | 39       | 24         |
      | eligible draw, 12 groups, 3 plays a side  | 77       | 58         |
      | eligible draw from the pool, 24 groups    | 70       | 50         |
      | eligible draw from the pool, 36 groups    | 86       | 70         |
      | agent-wide draw from the pool, 36 groups  | 19       | 9          |

  Scenario: B176.5 Where the groups are drawn matters more than how many
    When the power suite plays 4000 runs of every design
    Then "agent-wide draw from the pool, 36 groups" detects less often than "eligible draw, 12 groups" at note 166's line
    And "eligible draw, 12 groups, 3 plays a side" detects more often than "eligible draw, 12 groups" at note 166's line

  Scenario: B176.6 An objective with more values ties less often and detects at least as often
    When the power suite plays 4000 runs of every design
    Then "eligible, 24 groups, a 5-value objective" ties less often than "eligible draw from the pool, 24 groups"
    And "eligible, 24 groups, a 5-value objective" detects at least as often as "eligible draw from the pool, 24 groups" at note 166's line
    And "eligible, 24 groups, an 11-value objective" ties less often than "eligible, 24 groups, a 5-value objective"
