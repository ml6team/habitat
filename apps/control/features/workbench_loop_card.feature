Feature: A card for each learning loop, and a case panel that can be read
  A learning loop of the harness is read as one card, built by control: the candidates, the
  diagnosis, the plan, the change set, the screen, the held-out reading and the decision, every
  move, and how the configuration in effect at its end performed against the loop before's,
  compared only on the same cases. The pages and the CLI print the same card. A journey played
  several times at once is one case a play. Design note 168. All data is synthetic.

  Scenario: B168.1 Held-out cases are counted on the card, never listed
    Given a synthetic harness experiment with two learning loops
    When the cards are read
    Then no held-out task or case appears in any card or in the CLI's lines
    And loop 1's held-out reading gives 7 tasks with 0 won, 0 lost and 7 tied

  Scenario: B168.2 Two configurations played on different cases are not compared
    Given a synthetic harness experiment whose second loop adopted with arms on different cases
    When the cards are read
    Then loop 2's performance shows no change and says the configurations were played on different cases

  Scenario: B168.3 A loop that adopted nothing is unchanged
    Given a synthetic harness experiment with two learning loops
    When the cards are read
    Then loop 1's performance reads "Unchanged: nothing adopted." against the baseline condition
    And loop 2's performance reads "Unchanged: nothing adopted." against learning loop 1
    And neither performance holds a count shown as a change
    Given a synthetic harness experiment whose first loop adopted and a check reverted it
    When the cards are read
    Then loop 1's performance reads "Unchanged: the adoption was reverted."

  Scenario: B168.4 A loop with no plan says why
    Given a synthetic harness experiment whose loop chose no diagnosis
    When the cards are read
    Then loop 1's card has no plan and says why: no diagnosis could be tried

  Scenario: B168.5 A loop that finished is not the final checkpoint
    Given a synthetic harness experiment with two learning loops
    When the experiment's rows are read
    Then loop 2 is not the final checkpoint
    Given the same experiment with a last run that recorded the chain's stop and finished no loop
    When the experiment's rows are read
    Then that run's row is the final checkpoint

  Scenario: B168.6 A playbook change reads as a playbook
    Given a synthetic harness experiment with two learning loops
    When the experiment's rows are read
    Then loop 1's change reads "A new playbook for Dev"
    And loop 2's change reads "New instructions for Dev"

  Scenario: B168.7 A loop of before the harness has no card
    Given the recorded experiment with four learning loops
    When the experiment's rows are read
    Then no row has a card

  Scenario: B168.8 The candidates, chosen and left out
    Given a synthetic harness experiment with two learning loops
    When the cards are read
    Then loop 1's candidates name the chosen one, one ranked second, and Kai left out because it "selects 4 held-out cases"
    And loop 2's candidates, derived with no CandidatesRanked, name loop 1's choice "tried in learning loop 1" and Kai left out
    And loop 2's card says the record does not say how its other candidates ranked

  Scenario: B168.9 to B168.14 The loop's records on the card
    Given a synthetic harness experiment with two learning loops
    When the cards are read
    Then loop 1's diagnosis gives its failure class, cause, refutation, 7 learning cases failed of 7 on the survey and 8 held-out cases
    And loop 1's plan gives its prediction, what it puts at risk and one change at the context lever
    And loop 1's change set gives its lines on the playbook
    And loop 1's screen gives 3 of 7 failure points fixed and 0 of 2 guard points broken, the plan's risk not checked by name
    And loop 1's decision is refused by the lab agent, with its reason and the rule's line
    And loop 1 lists its moves with their reasons, seconds and tokens, and a refused move with why

  Scenario: B168.15 An adopting loop is compared on the cases both configurations played
    Given a synthetic harness experiment whose first loop adopted with arms on the same cases
    When the cards are read
    Then loop 1's performance compares the held-out tasks and the pinned set, each with the number of cases it rests on
    And it gives right, wrong, not verified and to a person for each side
    And its gain is provisional with the reason "no check yet"
    And loop 2's minutes and tokens are set against loop 1's, with the running total since the baseline condition

  Scenario: B168.16 Under the protocol the card gives the residual reading and stale observations
    Given a synthetic harness experiment under the evidence protocol with an observation of an older configuration
    When the cards are read
    Then loop 2's card says no plan is in effect to read a residual for
    And it counts the stale observation batch

  Scenario: B168.17 The candidates are recorded once a loop
    Given candidates ranked by the fixed order with one left out
    When the event for them is built
    Then it names the chosen record, each candidate's rank and failed survey work, and the one left out with its reason

  Scenario: B168.18 The CLI prints the cards
    Given a synthetic harness experiment with two learning loops
    When the CLI's lines for the experiment's loops are printed
    Then they hold each loop's headline, performance, candidates, diagnosis, plan, screen, decision and moves, oldest first

  Scenario: B168.19 A journey played several times at once is one case a play
    Given a run that played one journey three times at once, each play with two visits
    When the run is read
    Then it holds three cases of two steps each, each the episodes its completion names
    Given the same run with a fourth play still in flight
    When the run is read
    Then the play in flight is one case of its own under its latest start
