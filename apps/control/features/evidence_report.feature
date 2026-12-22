Feature: An experiment's report says what was covered, what it cost and what may be claimed
  One pure function reads an experiment's logs and the record's model calls: coverage by risk
  for each change set, every model call assigned once, the kind of each result's claim and
  the screen's own record. The CLI prints it from the record alone; the card shows its
  coverage, and a harness loop's row reads its result. Design note 169, parts 5 and 9.

  Background:
    Given a recorded experiment of two harness loops on a synthetic world, both refused

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B169.16 A risk no guard point covered is named, and nothing is called preserved
    Given loop 1's screen held guard points at "update_reservation_passengers" only
    And the changed agent's source cases used "book_reservation", "cancel_reservation" and "update_reservation_passengers"
    When the report is built
    Then loop 1's coverage names "book_reservation", "cancel_reservation", "a required handoff" and "a valid denial" as not covered
    And loop 1's coverage does not read as preserved

  Scenario: B169.23 No model call is left out of the reconciliation, and none is counted twice
    Given model calls of every move, of the lab agent's choosing, of a check and one of no move
    When the report is built
    Then every call is assigned to exactly one of a move, the choosing, a check or no move
    And the four totals add up to the calls' total
    And the call of no move is named by its work

  Scenario: B169.31 A harness loop's row verdict reads its result, not its screen
    When the experiment's rows are built
    Then loop 1's row verdict is "no_better" with the decision "Refused by the lab agent"
    And loop 1's row gives no screen count as its reason

  # --- What it gives -------------------------------------------------------------------------

  Scenario: B169.23 Per move the recorded tokens are set beside its calls' by role
    Given model calls of every move, of the lab agent's choosing, of a check and one of no move
    When the report is built
    Then loop 1's run_loop gives its recorded tokens beside its calls' tokens of the agent, the customer and the judge

  Scenario: B169.24 Each result's claim has a kind
    Given loop 1's held-out groups were used by an earlier experiment
    When the report is built
    Then loop 1's claim is "exploratory", saying "used before"
    And an experiment run that measured nothing has the claim "no evidence"

  Scenario: B169.28 The screen's own record
    Given loop 2's screen was favourable and its held-out reading lost 2 tasks
    When the report is built
    Then the screen's record counts 1 harm missed, with its minutes to the reading that showed it
    And the screen's record gives its precision and the tokens avoided net of its own

  Scenario: B169.32 The card gives both learning counts and says why they differ
    When the experiment's rows are built
    Then loop 2's card gives the class's learning tasks of the survey and the diagnosis's count across the record
    And loop 2's card says the experiment's log holds no mark of the evidence protocol

  Scenario: B169.33 The CLI prints the report and the four records from the record alone
    When "habitat experiment" prints the report and the evidence
    Then the lines give coverage, the reconciliation, the claims and the register's held-out uses
    And no held-out task is named in them
