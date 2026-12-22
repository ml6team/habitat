Feature: A claim is registered, then confirmed once on fresh work
  An experiment run's final configuration is compared with its start on fresh held-out groups
  that a typed predicate selects, under a registration recorded before any play, by one
  paired look and an exact sign test at a calibrated threshold. Affected work is read slice
  by slice with a bound. Note 166's line is reported beside, on the same groups. Design note
  170, parts 1 to 4 and 6.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B170.1 A group any experiment used before is never drawn
    Given Kai's department holds the held-out groups "h1, h2, h3, h4, h5, h6, h7, h8, h9, h10"
    And the register shows "h2, h5" used by the experiment "an-earlier-one"
    When a confirmation is registered for Kai with a cap of 12 groups
    Then its split manifest holds 8 groups
    And its split manifest holds none of "h2, h5"

  Scenario Outline: B170.2 A predicate that could select on the outcome is refused
    When the predicate "<clause>" is checked against the feature table
    Then it is refused, saying "<said>"

    Examples:
      | clause                 | said                              |
      | outcome eq pass        | known only after the decision     |
      | tools_called in book   | known only after the decision     |
      | colour eq red          | names no feature of the table     |
      | ending ge 3            | compares a text with a number     |
      | agent like ka%         | no such comparison                |

  Scenario: B170.3 A pool too small to claim spends no group
    Given Kai's department holds the held-out groups "h1, h2, h3, h4"
    When a confirmation is registered for Kai with a cap of 12 groups
    Then its claim is "insufficient evidence"
    And it says "4 fresh groups: the calibrated line needs 5 even if every one is won"
    And its split manifest holds 0 groups

  Scenario: B170.4 A confirmation is played only under its recorded registration
    Given Kai's department holds the held-out groups "h1, h2, h3, h4, h5, h6, h7, h8"
    And a confirmation for Kai with a cap of 12 groups was registered
    When it is asked again with a cap of 8 groups
    Then it is refused, saying "its registration has changed"

  Scenario: B170.4 A registration already read is not looked at again
    Given Kai's department holds the held-out groups "h1, h2, h3, h4, h5, h6, h7, h8"
    And a confirmation for Kai with a cap of 12 groups was registered
    And it was read
    When it is asked again with a cap of 12 groups
    Then it is refused, saying "one terminal look"

  Scenario: B170.5 One finalist an experiment run
    Given Kai's department holds the held-out groups "h1, h2, h3, h4, h5, h6, h7, h8"
    And a confirmation for Kai with a cap of 12 groups was registered
    When another candidate is registered in the same experiment run
    Then it is refused, saying "one finalist an experiment run"

  Scenario Outline: B170.6 A slice is preserved only when its bound clears the tolerance
    When a slice of tolerance <tolerance> reads <won> won, <lost> lost and <tied> tied groups
    Then the slice reads "<reading>"

    Examples:
      | tolerance | won | lost | tied | reading               |
      | 0.10      | 0   | 0    | 0    | inconclusive coverage |
      | 0.10      | 0   | 0    | 12   | inconclusive coverage |
      | 0.10      | 0   | 0    | 40   | preserved             |
      | 0.10      | 0   | 6    | 2    | harm                  |

  Scenario: B170.6 A hard invariant that lost one group is a hard failure, whatever the rest
    When a hard slice reads 3 won, 1 lost and 30 tied groups
    Then the slice reads "hard failure"
    And the gain is not reduced by it

  Scenario: B170.7 A confirmation of a configuration no longer in effect is withdrawn
    Given a confirmation of the configuration "c-2" that read "confirmed"
    When the configuration in effect is "c-1"
    Then its claim is "withdrawn"
    And it says "the configuration confirmed is no longer in effect"

  Scenario: B170.8 A design below the detection target names the cap that would meet it
    When a confirmation of 12 groups is designed for a change that wins 80 percent
    Then it is not sufficient
    And it says "18 groups would meet it"
    And its threshold holds the false-claim rate within 5 percent for every number of untied groups up to 12

  Scenario: B170.9 harness.confirm needs version 2 of the protocol and a check
    When a spec sets harness.confirm with harness.evidence 1
    Then the spec is refused, saying "harness.confirm needs harness.evidence 2"

  Scenario: B170.9 A spec without harness.confirm keeps its digest
    Given a spec of version 2 without harness.confirm
    Then its digest is the digest it had before note 170

  Scenario: B170.10 An unknown outcome counts for neither arm
    When a group's plays read "pass, ungradable" with the change and "fail, fail" without
    Then the group is won on 1 known pair

  Scenario: B170.10 Too few known groups is insufficient evidence
    Given a registration of 8 groups
    When 4 of its groups have no known pair and the other 4 are won
    Then its claim is "insufficient evidence"

  Scenario: B170.10 A registration with no reading is stopped before its look
    Given a registration of 8 groups
    When the experiment ended before its reading
    Then its claim is "stopped before its look"

  # --- What it gives -------------------------------------------------------------------------

  Scenario: B170.11 The registration holds everything a claim depends on, with its digest
    Given Kai's department holds the held-out groups "h1, h2, h3, h4, h5, h6, h7, h8"
    When a confirmation is registered for Kai with a cap of 12 groups
    Then the registration holds the parent, the candidate, the workload, the membership, the split manifest, the outcome, the tolerances, the seed schedule, the cap, the stopping rule, the family and the design
    And its digest changes when its cap changes
    And its design gives note 166's line beside the registered threshold

  Scenario: B170.12 The members are the fresh groups the predicate selects
    Given a feature table of 6 groups of Kai and 4 of Dev, 2 of Kai's ending in a handoff
    When the predicate "agent eq kai; ending eq handoff" selects members
    Then it selects 2 groups
    And the predicate's digest is the same when its clauses are given in another order

  Scenario: B170.12 The draw is a function of the experiment and its experiment run
    Given Kai's department holds the held-out groups "h1, h2, h3, h4, h5, h6, h7, h8"
    When a confirmation is registered twice for the same experiment run with a cap of 6 groups
    Then both split manifests are the same
    And the manifest for another experiment run differs

  Scenario: B170.13 Both arms play every group with the same seeds; the first arm is drawn
    Given Kai's department holds the held-out groups "h1, h2, h3, h4, h5, h6, h7, h8"
    When a confirmation is registered for Kai with a cap of 12 groups and 3 plays a group
    Then each group's seeds are 1, 2 and 3 in both arms
    And some groups play the change first and some the start first

  Scenario: B170.13 A group's replicates are aggregated before the test
    When a group's plays read "pass, pass, fail" with the change and "pass, fail, fail" without
    Then the group is won on 3 known pairs

  Scenario: B170.14 The reading gives the test, its bound, and note 166's line beside
    Given a registration of 12 groups
    When it reads 7 won, 1 lost and 4 tied groups
    Then its claim is "confirmed"
    And it says "7 won, 1 lost, 4 tied of 12 fresh groups, p 0.0352 against 0.0352"
    And it says "note 166's line on the same groups: would verify"
    And Tango's lower bound is above 0

  Scenario: B170.14 Note 166's line and the registered threshold can disagree, and each is said
    Given a registration of 12 groups
    When it reads 6 won, 1 lost and 5 tied groups
    Then its claim is "not confirmed"
    And it says "note 166's line on the same groups: would verify"

  Scenario: B170.15 The required slices come from the diff, the processes, past harms and the plan
    When the slices are required for a change set of Dev that touched "book_reservation" with the plan's risks "a valid denial" and a past harm at "the shopping trip's Airline visit"
    Then a slice "book_reservation" comes from the diff
    And a slice for each of Dev's other visits comes from the process graph
    And a slice "the shopping trip's Airline visit" comes from a past harm
    And a slice "a valid denial" comes from the plan's risks and is a hard invariant

  Scenario: B170.16 A process visit is read from the check's plays against the reference
    When a process visit reads 5 of 5 plays with the change against 9 of 10 in the reference, at a tolerance of 0.10
    Then the slice reads "inconclusive coverage"
    And its lower bound is below -0.10

  Scenario: B170.21 A claim is made of the one measurement, not of the loops' sum
    Given two learning loops that gained 20 and 15 points on their own classes
    And a confirmation of the configuration in effect that read "confirmed" with a gain of 25 points
    Then the claim's gain is 25 points
    And it says "per-loop gains are not added into a claim"
