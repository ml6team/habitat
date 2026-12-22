Feature: Experiments A and B offline: which rules choose the next test, and which input limits the gain
  Experiment A plays the existing strategy, a deterministic baseline and the new strategy at
  one cost schedule and candidate menu on synthetic worlds with known effects; experiment E,
  simulated, adds the new strategy without its memory. Experiment B crosses discovered and
  supplied diagnoses with generated and supplied remedies, beside a bad remedy and an unchanged
  agent. Seeded emulations of the rules, not of a model. Design note 173.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B173.1 A. In a world with no beneficial intervention the new strategy keeps no harm
    When the strategy suite plays 500 paired seeds
    Then in "no beneficial intervention" the new strategy keeps harm in no run
    And in "no beneficial intervention" the new strategy's false verified share is below the baseline's

  Scenario: B173.2 A. The new strategy plays no vanished symptom and no reverted retry
    When the strategy suite plays 500 paired seeds
    Then in "a vanished symptom" the new strategy spends no redundant minutes and the existing one does
    And in "a reverted retry" the new strategy spends no redundant minutes and the existing one does

  Scenario: B173.3 A. A harmful claim of every case is rejected before any play
    When the strategy suite plays 500 paired seeds
    Then in "a claim of every case" the new strategy rejects harm after 0 minutes

  Scenario: B173.7 B. The controls stay unverified
    When the crossing plays 1000 seeds with learners right half the time at 12 groups
    Then the bad remedy is verified in at most 1% of runs
    And the unchanged agent is verified in at most 5% of runs

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B173.4 A. Counts inflated by the lab's own replays cost the existing strategy its gain
    When the strategy suite plays 500 paired seeds
    Then in "counts inflated by replays" the existing strategy gains nothing and the new strategy gains

  Scenario: B173.5 E. Without its memory the new strategy retries what was reverted
    When the strategy suite plays 500 paired seeds
    Then in "a reverted retry" the new strategy without memory spends more hours than the new strategy

  Scenario: B173.6 A. The registered line trades detection for fewer false claims
    When the strategy suite plays 500 paired seeds
    Then in "one good fix" the new strategy misses more than the baseline and verifies falsely less often

  Scenario: B173.8 B. A weak diagnostic agent shows as the diagnosis limiting the gain
    When the crossing plays 1000 seeds with a diagnosis right 20% and a remedy valid 90% of the time at 12 groups
    Then the reading says "the diagnosis limits the gain"

  Scenario: B173.8 B. A weak performance agent shows as the remedy limiting the gain
    When the crossing plays 1000 seeds with a diagnosis right 90% and a remedy valid 20% of the time at 12 groups
    Then the reading says "the remedy limits the gain"

  Scenario: B173.8 B. At 12 groups learners right half the time are not told apart; at 24 they are
    When the crossing plays 1000 seeds with learners right half the time at 12 groups
    Then the reading says "neither input is told apart at this size"
    When the crossing plays 1000 seeds with learners right half the time at 24 groups
    Then the reading says "both the diagnosis and the remedy limit the gain"
