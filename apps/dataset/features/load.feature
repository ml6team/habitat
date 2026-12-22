Feature: An export loads into an environment's database
  The loader reads an export's files, adapts them and writes cases, steps, spans and
  outcomes through the contract, so the three servers answer on a deployment the harness was
  not built on. Design note 159 §2.

  @docker
  Scenario: B159.37 The synthetic export loads as cases, steps, spans and outcomes
    Given the synthetic export of a support desk
    When it is loaded into a second environment's database
    Then the contract's views of the two partitions hold every case of the export between them
    And the steps are in the departments the organisation declares
    And the outcomes hold the export's scores with who gave each
    And a case without a score has no outcome
    And the hand-overs are spans marked inferred
    And the index holds the export's model calls and tool calls
    When it is loaded again
    Then nothing is added
