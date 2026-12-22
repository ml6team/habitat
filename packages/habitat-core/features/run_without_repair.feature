Feature: A run that needs no repair: replays read back, time over both-passed pairs, the pinned set
  Design note 159 §6 and §8, build step 1. A replay's episode id says which replay it is, so a
  resumed step reads its grades back. Time is compared over the pairs both arms passed, and
  hand-overs to a person are their own figure. A pinned set of reliably passed tasks replaces
  the canary tasks. Pure functions; no I/O.

  Scenario Outline: B159.1 Pinned settings out of bounds are refused
    Given a classes spec for kai whose pinned <field> is <value>
    When it is loaded
    Then it is refused, naming "<field>"

    Examples:
      | field   | value |
      | plays   | 1     |
      | plays   | 7     |
      | least   | 1     |
      | least   | 5     |
      | replays | 0     |
      | replays | 7     |
      | margin  | 0.6   |

  Scenario: B159.1 A spec that sets a pinned set and canary replays is refused
    Given a classes spec for kai with a pinned set and 4 canary replays
    When it is loaded
    Then it is refused, naming "canary_replays"

  Scenario: B159.1 The recommended pinned settings load
    Given a classes spec for kai with a plain pinned set
    When it is loaded
    Then it loads with a pinned set of 4 plays, at least 3 passed, 2 replays and a margin of 0.15

  Scenario: B159.6 A replay's episode id holds its arm, target and number
    Given the replay of arm 1, target "survey3" and number 5 under work "held-out-2-ab12cd34"
    Then its episode id read back under that work gives arm 1, target "survey3" and number 5
    And read back under work "held-out-2-ffffffff" it gives nothing
    And the episode id "survey-kai-4-0a1b2c" read back under that work gives nothing

  Scenario: B159.6 Two configurations have two digests, and one configuration one
    Given two configurations that differ in one agent's context
    Then their digests differ, and each is 8 hex characters the same every time

  Scenario: B159.4 A change slower over the pairs both passed is not adopted
    Given replays of 30 where the change won 12 pairs, lost 2 and both passed 7, the pairs both passed at 1410 s with the change and 1090 s without
    When they are judged for the quality route with a margin of 0.2
    Then the change is not adopted, and the words read "on its visits: passed 19 of 30 with the change, 9 of 30 without (won 12, lost 2, p 0.006), over 7 pairs both passed, 1410 s a visit against 1090, slower by more than 20%: not adopted"

  Scenario: B159.10 Time is read over the pairs both passed, not over every replay
    Given replays of 30 where the change won 12 pairs, lost 2 and both passed 7, the pairs both passed at 1150 s with the change and 1000 s without, and every other replay with the change at 2600 s against 1700 s
    When they are judged for the quality route with a margin of 0.2
    Then the change is adopted, and the words read "on its visits: passed 19 of 30 with the change, 9 of 30 without (won 12, lost 2, p 0.006): adopted"
    And the verdict counts 7 pairs both passed, at 1150 s with the change and 1000 s without

  Scenario: B159.10 With no pair both passed, time is not compared
    Given replays of 8 where the change won 6 pairs, lost 0 and both passed 0, every replay with the change at 900 s against 300 s
    When they are judged for the quality route with a margin of 0.2
    Then the change is adopted, and the words read "on its visits: passed 6 of 8 with the change, 0 of 8 without (won 6, lost 0, p 0.02), no pair both passed, time not compared: adopted"

  Scenario: B159.5 An efficiency change with no pair both passed is not adopted
    Given replays of 8 where the change won 1 pairs, lost 1 and both passed 0, every replay with the change at 100 s against 300 s
    When they are judged for the efficiency route with a margin of 0.2
    Then the change is not adopted, and the words read "on its visits: passed 1 of 8 with the change, 1 of 8 without (won 1, lost 1), no pair both passed, time not compared: not adopted"

  Scenario: B159.11 Hand-overs to a person are counted for each arm
    Given replays of 30 where the change won 12 pairs, lost 2 and both passed 7, the pairs both passed at 1150 s with the change and 1000 s without
    And 9 failed replays with the change and 17 without ended with the case handed to a person
    When they are judged for the quality route with a margin of 0.2
    Then the change is adopted, and the words read "on its visits: passed 19 of 30 with the change, 9 of 30 without (won 12, lost 2, p 0.006); handed to a person 9 of 30 with the change, 17 of 30 without: adopted"
    And the verdict counts 9 hand-overs to a person with the change and 17 without

  Scenario: B159.12 A task passed at least 3 of its 4 plays is pinned
    Given plays where task a passed 4 of 4, task b 3 of 4, task c 2 of 4 and task d 0 of 4
    When the pinned set of at least 3 passes is read
    Then tasks a and b are pinned

  Scenario: B159.3 A pinned set that falls more than the margin refuses the change
    Given pinned replays that passed 9 of 16 with the change and 14 of 16 without
    When the pinned set is judged with a margin of 0.15
    Then it refuses the change, saying "on its pinned set: passed 9 of 16 with the change, 14 of 16 without, more than 0.15 lower: not adopted"

  Scenario: B159.15 A pinned set within the margin lets the change through
    Given pinned replays that passed 13 of 16 with the change and 14 of 16 without
    When the pinned set is judged with a margin of 0.15
    Then it lets the change through, saying "on its pinned set: passed 13 of 16 with the change, 14 of 16 without"

  Scenario: B159.13 An empty pinned set judges nothing
    Given pinned replays that passed 0 of 0 with the change and 0 of 0 without
    When the pinned set is judged with a margin of 0.15
    Then it lets the change through, saying "no pinned set"

  # The open items of steps 1 and 2: a later deadline continues a chain (B159.47).

  Scenario: B159.47 A run that recorded its chain's stop is finished, and its stop stands
    Given a run that recorded the chain's stop for its deadline, and ended
    Then the run is finished, and its standing stop is the deadline's

  Scenario: B159.47 A run resumed after its chain's stop is not finished, and its stop no longer stands
    Given a run that recorded the chain's stop for its deadline, and ended
    When the run records that the chain is resumed under the deadline "2026-12-12T06:00:00Z"
    Then the run is not finished, it has no standing stop, and its report names no stop
    And the deadline in force is "2026-12-12T06:00:00Z"
    And what it records after the resume is counted from the resume

  Scenario: B159.47 A stop recorded after a resume stands
    Given a run that recorded the chain's stop for its deadline, and ended
    When the run records that the chain is resumed under the deadline "2026-12-12T06:00:00Z"
    And the run records that the chain stops because no agent is open, and ends
    Then the run is finished, and its standing stop is the one after the resume
