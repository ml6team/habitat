Feature: The map's view: strip, camera, signs, and the band (design note 146 §2, §3, §5)
  One view. The strip across the top and the signs on the floor show the process of the case in
  focus. On a laptop `/map` opens on the whole floor and the close-up is one step in (amended
  21 Nov 2026); `/stage` opens on the close-up. The band under the
  floor holds one sentence and the cases handled.

  Scenario: B146.4 a case that was not verified is never shown as right
    Given a case whose step was completed and never graded, or graded ungradable
    When it is on the board
    Then it shows the ring and the words "not verified"
    And it is counted as not verified, never as right

  Scenario: B146.10 the strip and the signs follow the case in focus
    Given a case in progress
    When the map is shown
    Then the strip marks its finished steps done and its current step now
    And the steps after it are still to come
    And the sign of each step's zone carries the same number and the same mark
    And a zone that is no step of the process carries its name only

  Scenario: B146.10 the case in focus is the one that last moved
    Given several cases
    When nothing is picked
    Then the case in focus is the one whose latest event is the newest
    And with no case at all, the strip shows the environment's first process, every step to come
    Given a case, an agent or a station is picked
    Then the focus is the picked case, the case that agent last worked, or the case at that station

  Scenario: B146.11 the map opens on the whole floor (amended 21 Nov 2026)
    Given /map opens on a laptop with no view, zone, case or agent in its address
    When nothing is clicked
    Then it shows the whole floor at a whole-number scale: two at 1440 by 900
    And every zone is in view, and no inset is drawn

  Scenario: B146.11 an address that names something opens close on it
    Given /map opens with "view=close", a zone, a case or an agent in its address
    Then it shows the close-up, at a whole-number scale: four at 1440 by 900
    And nine tiles of the floor's depth are in view
    And what the address names is in view

  Scenario: B146.11 the room's map opens on the close-up
    Given /stage opens and nothing is clicked
    Then it shows the close-up, at a whole-number scale: five at 1920 by 1080
    And the case in focus is in view

  Scenario: B146.12 the inset is the way out, a zone the way back in
    Given the close-up
    When the inset is clicked
    Then the whole floor is shown, at three at 1920 by 1080 and two at 1440 by 900, every zone in view
    When a zone is then clicked
    Then the close-up returns on that zone
    And the view in the URL follows each time: "view=close" and the zone for the close-up, no view
      for the whole floor

  Scenario: B146.15 during a trial the board has two rows over the same cases
    Given a trial in progress
    When a block finishes
    Then both rows of the board gain that block's cases with their outcomes
    And each row's count of right equals the log's
    And the cases still to come are shown as waiting

  Scenario: B146.16 with no trial the board shows the last 20 finished cases
    Given no trial
    When the map is shown
    Then the board shows the last 20 finished cases, newest last
    And its counts of right, wrong and not verified equal the log's over those cases

  Scenario: B146.17 a request to a person is in the band, with its actions only when live
    Given a request to a person
    When the map is live
    Then the band says what is asked and offers its actions
    And the agent waits at the person's desk until it is answered
    When the map is a replay
    Then the band says what is asked and offers no action

  Scenario: B146.21 nothing overlaps a name tag or a sign, and the page does not scroll
    Given the map at 1440 by 900 and at 1920 by 1080
    When it is shown
    Then no name tag, sign or bubble overlaps another's text
    And the page does not scroll

  Scenario: The sentence says what is happening in at most 14 words
    Given any prefix of a log
    When the band's sentence is derived
    Then it has at most 14 words
    And it names no run id, event count, profile, digest or layer id
