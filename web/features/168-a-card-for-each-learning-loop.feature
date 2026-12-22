Feature: The loop card and the case's path on the workbench (design note 168 §1, §5)
  The card is control's: the pages print it and write no sentence of their own for a loop. A
  case's path says what a tile is, and no tile is squeezed narrower than its words.

  Scenario: B168.21 a loop with no card shows none, and the final checkpoint has no decision
    Given an experiment's rows where the first loop has no card and the last is the final checkpoint
    When the Decisions page's loops are read
    Then the first loop's decision has no card lines
    And the final checkpoint is not among the decisions

  Scenario: B168.21 the card's first lines and a link on Decisions
    Given an experiment's rows where the second loop has a card
    When the Decisions page's loops are read
    Then the second loop's decision shows the card's headline and its performance line
    And it links to the Cases page with that loop picked

  Scenario: B168.21 the card on Cases, in control's words
    Given a loop's card that compared the two configurations on the same cases
    When the card is laid out for the Cases page
    Then the headline is first, the performance beside it with each comparison's cases
    And the sections follow in the card's order: candidates, diagnosis, plan, change set, screen, held out, moves
    And a held-out count is a number and no held-out task is named

  Scenario: B168.20 a long path is a list, one row a step
    Given a case whose path has 27 steps
    When its path is laid out
    Then it is a list of 27 rows, each labelled "Step n" in order
    And the heading says the path has 27 steps, each a visit to a department

  Scenario: B168.20 a short path is tiles that say what they are
    Given a case whose path has 3 steps
    When its path is laid out
    Then it is tiles labelled "Step 1", "Step 2" and "Step 3"
    And the heading says the path has 3 steps, each a visit to a department
