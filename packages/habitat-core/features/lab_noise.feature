Feature: A layer experiment adopts less noise and stops panels that cannot win
  A candidate the panel would promote on quality is confirmed on customers neither arm met,
  and a candidate's panel stops once neither route could adopt it. Design note 137.

  Scenario: B137.1 A promotion the fresh customers do not confirm is not adopted
    Given a candidate that won 5 and lost 1 of the panel's discordant items
    When both arms replay those items on fresh customers and the candidate wins 2 and loses 2
    Then the confirmation does not hold and says "not confirmed: 2 won, 2 lost on 6 fresh pairs"

  Scenario: B137.2 A panel never stops while the quality route is in reach
    Given an incumbent that failed 12 of 39 panel items
    When the candidate has won 3 and lost 0 of the first 10 items it finished
    Then the panel goes on

  Scenario: B137.2 A panel never stops while the efficiency route is open
    Given an incumbent that failed 12 of 39 panel items
    When the candidate has won 0 and lost 1 of the first 20 items it finished, in half the seconds
    Then the panel goes on

  Scenario: B137.6 Confirmation replays each discordant item on customers neither arm met
    Given a candidate that won 5 and lost 1 of the panel's discordant items
    Then the confirmation's items are those 6 items at their seed plus the panel's 3 repeats
    When both arms replay those items on fresh customers and the candidate wins 3 and loses 1
    Then the confirmation holds and says "confirmed: 3 won, 1 lost on 6 fresh pairs"

  Scenario: B137.7 A panel that can no longer be adopted stops at its best case
    Given an incumbent that failed 12 of 39 panel items
    When the candidate has won 0 and lost 4 of the first 20 items it finished, in the same seconds
    Then the panel stops after 20 of 39 items
    And the step is "regressed" with the best case's gain
    And the layer observes the best case's gain, not the finished items'

  Scenario: B137.7 The items the incumbent failed are played first
    Given an incumbent that failed 12 of 39 panel items
    Then the curtailed panel starts those 12 items first, in panel order

  Scenario: B137.8 Curtailment decides as the full panel does on quality
    Then for any outcomes, a curtailed panel is never one the full panel promotes on quality

  Scenario Outline: B137.3 A start never reuses an episode of another configuration
    Given another run whose episode of the first panel item played <difference>
    When the start's reusable episodes are read from that run
    Then the first panel item is not among them

    Examples:
      | difference                 |
      | another context            |
      | another harness            |
      | a model option             |
      | another profile            |
      | no team                    |
      | the train split            |
      | an outcome of tamper       |

  Scenario: B137.10 A start reuses the episodes that played its configuration, item by item
    Given another run whose episodes played the start's configuration on 30 of the 39 panel items
    When the start's reusable episodes are read from that run
    Then those 30 items are reusable, each with its episode and its archive

  Scenario: B137.12 Tasks that move weigh more than tasks that never change
    Then a task passed 2 of 4 times weighs more than one passed 4 of 4 or 0 of 4 times
    And a task never played weighs as much as any other task never played
    And every task weighs at least 0.02

  Scenario: B137.12 A round's train evidence counts every base train episode of the run
    Given a run with train episodes of task "3" under two contexts, 1 of 3 passed, and one on a variant
    Then task "3"'s evidence is 1 pass of 3 graded

  Scenario: B137.9 A lineage measured as a panel holds its selection tasks but the excluded ones
    Given a lineage measured as a panel of 3 repeats without tasks "106" and "110"
    When its condition's tasks are read
    Then it holds the selection split's tasks but "106" and "110", and no held-out task
    And its condition is measured at 3 repeats

  Scenario: B137.9 A lineage over journeys cannot be measured as a panel
    Then a lineage over journeys with a panel is refused
