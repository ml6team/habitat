Feature: A scenarios loop's record carries what the experiment's pages read
  Results leads with what runs now or why the chain stopped, the agents from the experiment
  memory, and the models step's shortlist; a record from before them reads as it did. A seed
  job the chain's stop ended is no learning loop, and the run that recorded the stop says what
  it played and for how long. Design note 144, §9.

  Scenario: B144.21 A record from before note 144 has no stop, memory, shortlist or deadline
    Given a scenarios loop's log from before note 144
    When its record is read
    Then the record has no chain stop, no memory, no shortlist and no deadline
    And the record's dump has none of their fields

  Scenario: B144.34 A seed job the chain's stop ended, recording only its stop line, is not a learning loop
    Given a scenarios seed job that recorded only that the chain stopped before learning loop 3
    When its record is read
    Then the record is not played: "the chain stopped before learning loop 3: learning loops 1 and 2 adopted nothing"
    And the record has no loop number, name, start or steps
    And its card has no learning loop and is marked not played

  Scenario: B144.34 A seed job carrying the chain's stop without a start is not a learning loop either
    Given a scenarios seed job whose chain stopped before loop 6 after 5 loops
    When its record is read
    Then the record is not played: "the chain stopped"
    And the record's chain stop says "loops 4 and 5 adopted nothing" for 5 loops
    And the record has no loop number, name, start or steps
    And its card has no learning loop and is marked not played

  Scenario: B144.34 The run that recorded the stop shows its minutes and a line for each search and checkpoint it played
    Given a scenarios run that recorded the chain's stop, searched the Shop and the Airline and played the final checkpoint, over 91 minutes
    When its record is read
    Then the record is played, its minutes first record to last 91
    And it played, in order, "environment, the Shop: nothing in its band", "environment, the Airline: nothing in its band" and "the final checkpoint: 1 of 7 visits, 0 of 3 journeys"
    And its card has finished after 91 minutes, titled "After the stop: the environment pass and the final checkpoint", with those lines

  Scenario: B144.34 Between its searches the stop's run has not finished
    Given a scenarios run that recorded the chain's stop and searched the Shop, its next search not yet started
    When its card is read
    Then it runs, has not finished, and shows no minutes

  Scenario: B144.34 A stop's run that searched no store is titled by the final checkpoint alone
    Given a scenarios run that recorded the chain's stop and played only the final checkpoint
    When its card is read
    Then its card is titled "After the stop: the final checkpoint", marked as the stop's
    And it played "the final checkpoint: 1 of 7 visits, 0 of 3 journeys"

  Scenario: B144.35 A learning loop's checkpoint is a line of its own, final or every fourth loop
    Given a learning loop whose run played the checkpoint on the evaluation layout under a plan without a final checkpoint
    When its record is read
    Then it played "the checkpoint: 2 of 7 visits, 1 of 3 journeys"
    And under a plan with a final checkpoint it played "the final checkpoint: 2 of 7 visits, 1 of 3 journeys"

  Scenario: B144.24 The stop's run is titled by what it plays and, while its environment pass plays, says what runs now
    Given a scenarios run whose chain stopped before loop 3, its environment pass searching the Shop
    When its card is read
    Then its card is titled "After the stop: the environment pass and the final checkpoint", marked as the stop's
    And it is running, saying what runs now

  Scenario: B144.21 A loop's record carries the experiment memory as it left it, the deadline and the shortlist
    Given a scenarios loop's log with its plan's deadline, a shortlist and the memory
    When its record is read
    Then the record's deadline is "2026-10-27T04:45:00Z"
    And the record's memory names lena's model settled in loop 1
    And the record's shortlist chose "qwen4b-none" and left out "e4b-low" from the planner

  Scenario: B144.25 A run of the processes is scored over its visits' episodes only, the start's from the run it was copied from
    Given a baseline run whose two visits' episodes and one other episode are recorded
    And a finished loop whose start is copied from it and whose run after its adoption names two of its own episodes beside an environment search's rollout
    When the loop's card is read with the baseline run as a source
    Then its start is scored over the baseline run's two visits only
    And its run after the adoption is scored over its two visits only, never the rollout
    And each store's visits name their located failures by kind
    And without the source its start counts its visits but has no scorecard
