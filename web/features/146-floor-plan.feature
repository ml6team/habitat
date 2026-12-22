Feature: The floor plan and the process line come from the environment (design note 146 §1, §2)
  floorPlan(environment) is pure: an open-plan floor with one zone per department, the lab, the
  lounge and a desk per person, either side of one aisle. A process is a line along the aisle
  with a spur to each step's zone. Nothing in it is drawn by hand for one environment.

  Scenario: B146.7 every department has one zone with a seat for each of its agents and people
    Given an environment
    When its floor plan is derived
    Then every department has exactly one zone
    And that zone has one seat for each of the department's agents and people, and no other
    And the lab and the lounge are present, each once
    And each person who answers requests has a desk
    And the departments fill the back row in the environment's order, then the front row
    And the lab is in the front row

  Scenario: B146.7 the floor is scaled to the organisation
    Given an organisation of one department with one agent and one person
    When its floor plan is derived
    Then the floor is 25 tiles wide, not the 37 of the approved mock-up's organisation
    And the lounge and the person's desk stand along the back wall beside the department
    And the lab stands along the front
    Given environments of one to eight departments, one to five agents each, one to three people
    Then no other sharing of the lounge and the people's desks between the rows is narrower
    And a zone along the back keeps its sign's row clear of anyone who stands in it

  Scenario: B146.7 zones do not overlap, whatever the environment's size
    Given environments of one to eight departments, one to five agents each, one to three people
    When each floor plan is derived
    Then no two zones overlap
    And every zone, seat, tray, stop and piece of furniture lies inside the outer wall
    And no two pieces of furniture stand on the same tile
    And no zone covers the aisle

  Scenario: B146.7 the same environment gives the same plan
    Given an environment
    When its floor plan is derived twice
    Then the two plans are equal

  Scenario: B146.7 the approved mock-up's organisation gives the approved geometry
    Given four departments of two seats each and one person
    When the floor plan is derived
    Then the floor is 37 tiles wide and 19 deep, the aisle's trunk on row 9
    And the four departments stand along the back wall, nine tiles apart
    And the lab, the lounge and the person's desk stand along the front, in that order

  Scenario: B146.22 one prop per function
    Given a department that declares one of the twelve functions
    When its zone is derived
    Then the zone shows that function's prop once, at the zone's prop tile
    Given a department with no function, or one outside the twelve
    Then its zone shows no prop
    Given two departments of the same function
    Then their zones show the same prop

  Scenario: B146.8 three environments, one code path
    Given the commerce demo, the library front desk and the back office with no requester
    When each is read from what the organisation's API serves
    Then each gives a floor plan and a process line through the same functions
    And each plan carries that environment's own departments, agents and people
    And a department that is no unit of the environment has no zone
    And an environment that declares no process still has one to show

  Scenario: B146.9 a process is a strip of stations and a line with a spur per step
    Given a process of an environment
    When its stations and its line are derived
    Then the stations list its steps in order, numbered from one
    And the line has one leg per step, ending at the stop of that step's zone
    And a step done by a person ends at that person's desk
    And the first leg starts at the entrance
    And every leg runs along the aisle's trunk and then down or up one spur
