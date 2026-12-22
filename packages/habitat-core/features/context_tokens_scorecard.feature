Feature: Every section's tokens on the scorecard
  Each episode reports the estimated tokens of the context sections it delivered; the
  scorecard holds each section's mean per episode over the episodes that reported any, and
  omits the measure when none did. The web's fold repeats it. Design note 107 §8.

  Scenario: B107.18 The scorecard holds each section's mean delivered tokens
    Given two finished episodes that delivered 100 and 200 playbook tokens and 50 and 50 example tokens
    And one finished episode that delivered no context section
    When the scorecard is folded
    Then its context holds 150 playbook tokens and 50 example tokens per episode over 2 episodes

  Scenario: B107.18 A scope without delivered sections omits the measure
    Given finished episodes that delivered no context section
    When the scorecard is folded
    Then it has no context measure
