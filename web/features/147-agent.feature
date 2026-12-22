Feature: Agent: what this agent is now, and how it got here (design note 147 §5)
  Left, the agent's card: its figure as on the map, what it is doing, its model, instructions
  and tools, and whom it asks where the workspace declares that. Right: how many of its last
  cases ended right, its changes, where it still fails, and what it is told.

  Scenario: The agent shown is the one in the address
    Given an agent in the address
    Then that agent is shown
    Given none
    Then the agent of the latest learning loop is shown

  Scenario: B147.17 the card, what it is doing, and how it got here
    Given an agent
    When Agent is shown
    Then its card's lines equal the agent's current configuration: model, instructions, tools, and whom it asks
    And the line for whom it asks is absent when the workspace declares no control for its role
    And what it is doing equals agentNow's state for it
    And "How it got here" lists its changes newest first, each adopted or not, with the learning loop that decided it

  Scenario: B147.18 the lines a change added are marked new
    Given an agent whose instructions a change added to
    When Agent is shown
    Then the added lines are marked "New in learning loop n"
    And the other lines are not marked

  Scenario: B147.25 where it still fails
    Given an agent with failed cases
    When Agent is shown
    Then "Where it still fails" has one bar per located kind and tool with its count
    And a failure with no location counts under "not located"
    And the bars' counts sum to the agent's failed cases
