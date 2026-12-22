Feature: The map's own capture (design note 146 §6, step 7)
  `habitat capture` takes stills and a short video of a replay's map without a person at a
  screen recorder. `make stage-video` renders the room's replay frame by frame from the frame
  number, never from the wall clock, so two renders of one run are the same video.

  Scenario: B146.24 stills of the map at two sizes
    Given a replay and the built frontend
    When the capture runs
    Then it writes a still of the close-up and one of the whole floor at 1280 by 720 and at 1920 by 1080
    And one still per key moment of the replay, named by its order and its name
    And nobody is on the way in any still
    And a short video of the room's replay at each size

  Scenario: B146.25 the room's replay is rendered from the frame number
    Given the room's replay opened for capture
    Then it does not start by itself, and says how long it is
    When a frame is asked for
    Then the page's clock is that frame's second
    And a figure on its way is where that second puts it
    And the camera moves towards where it looks by the time between two frames, not by the wall clock
    When the same frames are rendered again from the first
    Then every frame is the same picture
