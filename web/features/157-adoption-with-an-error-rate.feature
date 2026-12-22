Feature: Each visit of the checkpoints on the Experiment page (design note 157 §5)
  "Before" and "after" are the checkpoints' plays, never the first play alone: each visit's
  passes over each checkpoint's plays with a Wilson 95% interval, and its word. Learning shows
  in outcomes only at a visit fixed with no visit broken.

  Scenario: B157.20 the Experiment page shows each visit's passes, interval and verdict
    Given an experiment whose two checkpoints were each played five times
    When the Experiment page is drawn
    Then each visit has a row with its passes of each checkpoint's plays, their Wilson interval, and its verdict
    And the transfer sentence reads both checkpoints' plays as ranges

  Scenario: B157.21 learning shows only at a visit fixed with none broken
    Given an experiment whose final checkpoint fixed one visit and broke none
    When the Experiment page is drawn
    Then it says learning shows at that visit
    Given an experiment whose final checkpoint fixed one visit and broke another
    When the Experiment page is drawn
    Then it never says learning shows, and names the visit broken
