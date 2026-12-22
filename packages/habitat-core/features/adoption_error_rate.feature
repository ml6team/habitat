Feature: Adoption with an error rate
  A positive step is replayed on its most reproducible visit, twenty times with the change and
  twenty without, and adopted only when its won pairs pass a one-sided sign test at α 0.10 and
  it is no slower than a margin allows. Two sets of plays are compared visit by visit by one
  rule: broken or fixed at one-sided Fisher p < 0.05, else unchanged or unclear. Design note
  157 §1, §2, §3 and §5.

  Scenario: B157.1 More than twenty visit replays are refused
    Given a scenarios spec whose screen replays each visit 21 times
    When it is loaded
    Then it is refused, naming "visit_replays"

  Scenario: B157.1 Twenty visit replays load
    Given a scenarios spec whose screen replays each visit 20 times
    When it is loaded
    Then it loads with 20 visit replays

  Scenario Outline: B157.2 Reference plays outside two to ten, or on a spec not over the scenarios, are refused
    Given a spec with <plays> reference plays whose subject is <subject>
    When it is loaded
    Then it is refused, naming "reference_plays"

    Examples:
      | plays | subject   |
      | 1     | scenarios |
      | 11    | scenarios |
      | 10    | none      |

  Scenario: B157.2 Ten reference plays and a named starting checkpoint load
    Given a scenarios spec with 10 reference plays and a starting checkpoint named "exp-noise-layers-s0"
    When it is loaded
    Then it loads with 10 reference plays and that starting checkpoint

  Scenario: B157.4 Three pairs won and none lost do not pass the sign test
    Given visit replays where the change won 3 pairs and lost none of 3, at 300 s a visit in each arm
    When they are judged for the quality route with a margin of 0.2
    Then the change is not adopted, and the words read "on its visits: passed 3 of 3 with the change, 0 of 3 without (won 3, lost 0, p 0.12): not adopted"

  Scenario: B157.4 Pairs won short of the sign test are not adopted
    Given visit replays of 20 where the change won 4 pairs and lost 2, at 300 s a visit in each arm
    When they are judged for the quality route with a margin of 0.2
    Then the change is not adopted, and the words read "on its visits: passed 9 of 20 with the change, 7 of 20 without (won 4, lost 2, p 0.34): not adopted"

  Scenario: B157.5 A change that passes the sign test but is slower than the margin is not adopted
    Given visit replays of 20 where the change won 8 pairs and lost 1, the change at 400 s a visit and the start at 300 s
    When they are judged for the quality route with a margin of 0.2
    Then the change is not adopted, and the words read "on its visits: passed 12 of 20 with the change, 5 of 20 without (won 8, lost 1, p 0.02), over 4 pairs both passed, 400 s a visit against 300, slower by more than 20%: not adopted"

  Scenario: B157.6 A change that passes the sign test within the margin is adopted
    Given visit replays of 20 where the change won 8 pairs and lost 1, the change at 350 s a visit and the start at 300 s
    When they are judged for the quality route with a margin of 0.2
    Then the change is adopted, and the words read "on its visits: passed 12 of 20 with the change, 5 of 20 without (won 8, lost 1, p 0.02): adopted"

  Scenario: B157.7 An efficiency change less than the margin faster is not adopted
    Given visit replays of 20 where neither arm won a pair, the change at 270 s a visit and the start at 300 s
    When they are judged for the efficiency route with a margin of 0.2
    Then the change is not adopted, and the words read "on its visits: passed 10 of 20 with the change, 10 of 20 without (won 0, lost 0), over 10 pairs both passed, 270 s a visit against 300, not 20% faster: not adopted"

  Scenario: B157.7 An efficiency change at least the margin faster and as right is adopted
    Given visit replays of 20 where neither arm won a pair, the change at 240 s a visit and the start at 300 s
    When they are judged for the efficiency route with a margin of 0.2
    Then the change is adopted, and the words read "on its visits: passed 10 of 20 with the change, 10 of 20 without (won 0, lost 0), over 10 pairs both passed, 240 s a visit against 300: adopted"

  Scenario: B157.8 Only the first visit of a step's failure points is replayed
    Given failure points at the Shop's shopping trip twice, then the Airline's cancelled trip
    When the step's replay target is chosen
    Then it is the Shop's shopping trip alone

  Scenario: B157.19 A visit gone from 10 of 13 to 0 of 3 reads broken at p 0.04
    Given a visit passed in 10 of 13 earlier plays and 0 of 3 later ones
    When the two are compared
    Then the visit reads "broken" at p 0.04 lower

  Scenario Outline: B157.19 Each visit reads one of four words
    Given a visit passed in <before> of <n> earlier plays and <after> of <m> later ones
    When the two are compared
    Then the visit reads "<verdict>"

    Examples:
      | before | n  | after | m | verdict   |
      | 0      | 13 | 0     | 10| unchanged |
      | 0      | 10 | 5     | 5 | fixed     |
      | 6      | 13 | 0     | 5 | unclear   |
      | 8      | 10 | 2     | 3 | unchanged |
      | 9      | 13 | 5     | 5 | unclear   |

  Scenario: B157.19 Each visit's passes carry a Wilson 95% interval and the plays their range
    Given ten plays of two visits, the first passed in 4 of them and the second in 7
    When their passes are read
    Then the first reads 4 of 10 from 0.17 to 0.69 and the second 7 of 10 from 0.40 to 0.89
    And the plays passed between 0 and 2 of 2 visits

  Scenario: B157.16 A visit broken at the loop's start already does not count against the loop
    Given a visit passed in 10 of 10 reference plays, 0 of 3 at the loop's start and 0 of 3 after it
    Then it is not among the visits that revert the loop
    Given a visit passed in 10 of 10 reference plays, 3 of 3 at the loop's start and 0 of 3 after it
    Then it is among the visits that revert the loop

  Scenario: B157.21 Learning shows only at a visit fixed with none broken
    Given one visit fixed and another broken
    Then learning shows at no visit
    Given one visit fixed and none broken
    Then learning shows at the fixed visit alone
