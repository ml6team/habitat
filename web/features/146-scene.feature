Feature: The scene, and the floor drawn from the atlas (design note 146 §1, §4)
  sceneFrom(plan, environment, now) is pure: every agent and person as a figure on a tile, where
  agentNow says the agent is. floorPicture(plan, atlas) is pure: what to paint where. The Phaser
  adapter only paints them and reports the tiles it drew.

  Scenario: B146.13 an agent stands where agentNow says
    Given an agent that is working, or free
    Then it sits at its own desk, seen from behind
    Given an agent that is studied, or on trial
    Then it is in the lab
    Given an agent that waits for a person
    Then it stands at that person's desk, facing them
    Given an agent that is set aside
    Then it is in the lounge
    And a person sits at their own desk, facing the floor

  Scenario: B146.13 an agent graded under seal is inside the lab's booth
    Given an agent that is graded under seal
    When the scene is derived
    Then it is in the lab, inside the booth, and no figure is drawn for it
    And the booth's blind is down and its lamp is lit; with nobody under seal the blind is up
    And its name tag is over the booth, and it has no bubble
    Given a second agent under seal at the same time
    Then that one stands in the lab

  Scenario: B146.13 nobody shares a tile
    Given several agents in the same place
    When the scene is derived
    Then each stands on a tile of its own, in the order the log named them
    And an agent with no place on the floor is listed as not placed, and not drawn

  Scenario: B146.13 a log's every prefix gives a scene
    Given the back office's event log
    When the scene is derived after each event
    Then every figure is on a tile inside the zone its state names
    And no two figures share a tile
    And the same prefix gives the same scene

  Scenario: Agents wear teal, people their own clothes (note 146 §4)
    Given an environment's agents and people
    When their looks are assigned
    Then every agent's look has the teal top and no person's has
    And up to twelve agents all look different
    And the same environment gives the same looks

  Scenario: The floor is painted from the atlas
    Given a floor plan and the compiled atlas
    When the floor's picture is derived
    Then every tile inside the wall has one floor tile: carpet in a department, the dark floor in the lab, the aisle's floor elsewhere
    And the back wall has a face on every column, a window where the plan has one
    And every piece of furniture, tray, prop and plant is painted once, from a frame the atlas holds
    And things paint back to front: a figure in front of a desk over it, a chair over the agent on it, a person over their chair

  Scenario: B146.13 the drawn tile equals the scene's tile
    Given the map is shown in a browser
    When no walk is under way
    Then the tiles the canvas reports equal the scene's tiles for every figure
