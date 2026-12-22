Feature: What the pages say of the checkpoints' plays and canary-only changes (design note 155)
  The transfer sentence reads the two checkpoints' plays as ranges, and a change adopted
  with no win at a failure point is counted apart from those that made an agent more right.

  Scenario: B155.8 overlapping checkpoint ranges are never "up from"
    Given an experiment whose starting and final checkpoints were played three times, their ranges overlapping
    When the Experiment page is drawn
    Then the transfer sentence says the final checkpoint is within the range of the starting checkpoint's plays

  Scenario: B155.9 the headline counts canary-only changes apart and does not say "It learned" for them
    Given an experiment whose only quality adoption won only at canaries
    When the Experiment page is drawn
    Then its headline says one change made an agent better at a canary, at no failure point
    And it never says "It learned"
