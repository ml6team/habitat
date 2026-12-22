Feature: The replay-only calibration suite over the whole adaptive policy
  The policy is simulated whole: a few candidates, noisy trials on learning groups, a lab
  agent that adopts what looks best, held-out looks with retries, then either note 166's line
  on those looks or a registered confirmation on fresh groups. Nine worlds, independent
  simulation seeds, each rate with its standard error and bounds. Design note 170, part 5.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B170.8 A target the suite does not meet is reported, never relaxed
    When the suite runs the planted-gain world with 12 fresh groups on 4 blocks of 150
    Then the registered confirmation's detection is reported against 80 percent by its lower bound
    And the registered threshold is the one designed for 12 groups

  Scenario: B170.10 A stopped experiment makes no claim on either line
    When the suite runs the stopped world with 12 fresh groups on 4 blocks of 150
    Then the registered confirmation made no claim
    And note 166's line made no claim
    And every adopted run reads "stopped before its look"

  Scenario: B170.10 Refusals are counted apart, and claims stay within the limit
    When the suite runs the refusal world with 12 fresh groups on 4 blocks of 250
    Then the provider's refusals are counted
    And the registered confirmation's false-claim rate has an upper bound within 5 percent

  # --- What it gives -------------------------------------------------------------------------

  Scenario: B170.17 Every world is run, both lines side by side
    When the suite runs every world with 12 fresh groups on 4 blocks of 100
    Then it reports the nine worlds
    And each world reports note 166's line and the registered confirmation
    And each rate has its standard error and its 95 percent bounds

  Scenario: B170.17 The blocks use independent seeds and the suite repeats exactly
    When the suite runs the no-effect world with 12 fresh groups on 4 blocks of 100
    Then its four blocks hold different experiment runs
    And running it again gives the same rates

  Scenario Outline: B170.18 The registered confirmation keeps false claims within 5 percent by its bound
    When the suite runs the <world> world with 12 fresh groups on 4 blocks of 250
    Then the registered confirmation's false-claim rate has an upper bound within 5 percent
    And note 166's line's false-claim rate is above the registered confirmation's

    Examples:
      | world                    |
      | no-effect                |
      | gain-on-repeated-traces  |

  Scenario: B170.18 Selection on the learning data does not leak into the claim
    When the suite runs the A/A world with 12 fresh groups on 4 blocks of 250
    Then the registered confirmation's false-claim rate has an upper bound within 5 percent

  Scenario: B170.18 Harm outside the class is read by protection, never as preserved
    When the suite runs the harm-outside-the-class world with 12 fresh groups on 4 blocks of 250
    Then protection read harm in some experiment runs
    And no claim of the registered confirmation read the harmed work as preserved
    And note 166's line claimed in some experiment runs and reported no harm

  Scenario: B170.18 A rare severe regression is never read preserved
    When the suite runs the rare-severe-regression world with 12 fresh groups on 4 blocks of 150
    Then the hard invariant's slice was read preserved in no experiment run

  Scenario: B170.18 Unknown outcomes leave the registered confirmation within the limit
    When the suite runs the missing-evidence world with 12 fresh groups on 4 blocks of 250
    Then the registered confirmation's false-claim rate has an upper bound within 5 percent
    And some experiment runs ended in insufficient evidence

  Scenario: B170.18 A larger pool meets the detection target where 12 groups do not
    When the suite runs the planted-gain world with 24 fresh groups on 4 blocks of 150
    Then the registered confirmation's detection is higher than with 12 fresh groups
