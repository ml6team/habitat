Feature: The office floor is laid out from the organisation, and badges open the doors
  One enterprise on one office floor: department rooms with workstations and a waiting area,
  a centre column with the review desk, and glass doors that open only for badge holders.
  Walking between rooms stands for the cost of switching context. Design note 030.

  Scenario: B030.1 An agent without the badge cannot reach a room's seats
    Given the reference office floor
    When a path is found for an agent with only the telecom badge to a seat in retail
    Then there is no path
    And no path for that agent to any telecom seat enters another department's room

  Scenario: B030.2 Paths step between adjacent walkable tiles
    Given the reference office floor
    When a path is found for an agent with every badge from a retail seat to a banking seat
    Then every step is between adjacent tiles and none is a wall
    And a path from a tile to itself is empty

  Scenario: B030.3 Rooms and facilities never overlap, and the review desk is always there
    Given an office floor for 3 departments with 2 seats each
    Then no room or facility overlaps another
    And every seat and waiting tile lies inside its room, off the walls
    And every door is in the wall facing the centre
    And the floor has a review desk

  Scenario: B030.4 An agent with two badges walks through both doors
    Given the reference office floor
    When a path is found for an agent with the retail and airline badges from a retail seat to an airline seat
    Then the path passes through the retail door and the airline door

  Scenario: B030.5 The same organisation gives the same floor
    Given the reference office floor
    When the floor is laid out again for the same departments
    Then the two layouts are equal

  Scenario Outline: B030.6 Walking time is path length over walking speed
    When a walk of <tiles> tiles is timed at 8 tiles a minute
    Then it takes <minutes> minutes

    Examples:
      | tiles | minutes |
      | 0     | 0       |
      | 1     | 1       |
      | 8     | 1       |
      | 9     | 2       |
      | 40    | 5       |

  Scenario: B030.7 A v0 log with the old layout keeps its hashes
    Given the sample run recorded before Phase 4
    When it is checked and folded
    Then it has no problems and its head hash is unchanged

  Scenario: B126.6 The process department has no room on the floor
    Given the reference workspace
    When its floor is laid out
    Then every unit has a room and the process department has none
    And the floor is as high as two rows of rooms
