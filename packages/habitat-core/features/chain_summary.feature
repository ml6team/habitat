Feature: The chain's summary counts the learning loops it played
  The chain's Markdown summary lists its learning loops, one line each. A seed job the chain's
  stop ended played nothing and is no learning loop (B144.34); the run that recorded the stop
  says the stop in its own words and what it played after it. Design note 174 (B174.5).

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B174.5 A seed job the chain's stop ended adds no learning loop and no line of its own
    Given a learning loop played as "Learning loop 1: Kai, the Telco" over 30 minutes
    And two seed jobs that recorded only that the chain stopped before learning loop 3
    When the chain's summary is written
    Then it counts 1 learning loop
    And no line names a loop "None"

  Scenario: B174.5 The run that recorded the stop is no learning loop either
    Given a learning loop played as "Learning loop 1: Kai, the Telco" over 30 minutes
    And the run that recorded the chain's stop and played only the final checkpoint
    When the chain's summary is written
    Then it counts 1 learning loop
    And no line names a loop "None"

  # --- What it says ----------------------------------------------------------------------------

  Scenario: B174.5 The summary says the stop, what was played after it, and the seed jobs not played
    Given a learning loop played as "Learning loop 1: Kai, the Telco" over 30 minutes
    And the run that recorded the chain's stop and played only the final checkpoint
    And two seed jobs that recorded only that the chain stopped before learning loop 3
    When the chain's summary is written
    Then its lines are, in order:
      | line                                                                                                                         |
      | # Chain `harness-x`: 1 learning loops                                                                                        |
      | - Learning loop 1: Kai, the Telco: adopted nothing; journeys passed - before, not played again after; 30 min                 |
      | - the chain stops: learning loops 1 and 2 adopted nothing; then the final checkpoint: 1 of 7 visits, 0 of 3 journeys; 91 min |
      | - 2 seed jobs not played: the chain stopped before learning loop 3: learning loops 1 and 2 adopted nothing                   |

  Scenario: B174.5 A loop that stopped for want of a candidate keeps its line
    Given a learning loop played as "Learning loop 1: Kai, the Telco" over 30 minutes
    And a loop that stopped because "no agent is open"
    When the chain's summary is written
    Then it counts 2 learning loops
    And a line reads "- the chain stopped: no agent is open"
