Feature: Figures walk along the line, and a case is carried to its next step (design note 146 §2, §4, §6)
  Motion is a pure function of the log and the clock: a trip starts at a logged event and
  takes a fixed time, so the same log and second give the same picture. Nobody walks for
  anything the log does not say, and nobody walks while the clock stands still.

  Scenario: B146.13 a walk follows the process line
    Given a floor plan and two tiles in different zones
    When the path between them is derived
    Then it leaves the first zone at its stop, runs along the aisle's trunk, and enters the other zone at its stop
    And every leg is straight, across or deep
    And it crosses no desk, tray, prop or booth of either zone
    Given two tiles in the same zone
    Then the path stays inside that zone

  Scenario: B146.13 an agent walks when the log moves it
    Given a log in which an agent is studied, then put on trial, then waits for a person
    When the trips are derived
    Then each change of place is one trip that starts at that event, from where the agent was to where the scene puts it
    And on trial both figures set off from the agent's own place, to the two benches
    And the old way's figure follows the new way's half a second later, each tagged by the agent's name until it sits
    And after the trial the one figure sets off from the new way's bench
    And an event that moves nobody starts no trip

  Scenario: B146.13 a case is carried to its next step
    Given an agent that hands a case on to a step in another department
    When the trips are derived
    Then the agent walks to that department's stop with the case and walks back without it
    Given the next step is in the agent's own department
    Then nobody walks
    Given an agent that waits for a person
    Then it carries what it asks about all the way to that person's desk

  Scenario: B146.19 a trip takes a fixed time and ends where the scene says
    Given a trip and the second it started at
    When the figures are placed at a later second
    Then before the trip's time is up the figure is on the path, as far along as the time passed
    And after it the figure is on its scene tile, in its scene pose
    And no trip takes longer than 3 seconds one way, however far
    And the same trips and second give the same places

  Scenario: B146.19 nobody walks while the clock stands still
    Given a replay that is paused, held at one second, or moved to a moment
    When the map is shown
    Then every figure is on its scene tile and the canvas says nobody walks
    Given a replay that is playing
    Then a figure whose place a logged event changed is drawn between the two places for a while
    And the canvas reports its tiles only once nobody walks, and they equal the scene's
    And the close-up stays with the figure on its way, from where it sets off to where it arrives
