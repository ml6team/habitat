Feature: The Frontier race and the Layer race are measured from the run
  The Frontier race places each agent at its tokens per task and verified success, one point
  per configuration epoch, and traces the agents no one beats on both. The Layer race
  reports what each layer spent and what the gate accepted. Neither claims a sealed score or
  a matched budget. Design note 056.

  Scenario: B056.2 An agent without recorded usage is unmeasured, never on the frontier
    Given "ava" completed 2 episodes with usage and "ben" completed 2 episodes without usage
    When the frontier is projected
    Then the points of "ben" carry no cost
    And "ben" is listed as unmeasured
    And the frontier of every frame leaves out "ben"

  Scenario: B056.3 One point per epoch, split at every promotion or rollback
    Given "ava" completed 2 episodes, 1 passing, at 1000 and 3000 tokens
    And a person promoted a new context for "ava"
    And "ava" then completed 2 episodes, both passing, at 500 and 1500 tokens
    And a person promoted a new harness for "ava"
    When the frontier is projected
    Then "ava" has 2 points
    And the first point of "ava" has success 0.5 and cost 2000
    And the second point of "ava" has success 1.0 and cost 1000

  Scenario: B056.4 The frontier holds exactly the points no other point beats
    Given three agents at tokens and success of 1000 and 0.5, 2000 and 0.8, and 3000 and 0.6
    When the frontier is projected
    Then the last frame's frontier holds the first two agents

  Scenario: B056.5 Owned agents are those with a model layer or an owned bundle
    Given "ava" has a model layer and "ben" has none
    And both completed episodes with usage
    When the frontier is projected
    Then the points of "ava" are owned and the points of "ben" are rented

  Scenario: B056.6 Accepted gain counts only decisions followed by a promotion
    Given a context round that evaluated 20 episodes and a gate decision on 20 paired validation episodes gaining 0.10 that a person promoted
    And a second context candidate the gate rejected without validation evidence
    And a harness round that evaluated 10 episodes and a gate decision on 10 paired validation episodes gaining 0.04 that a person promoted
    When the layer race is projected
    Then the context row has an accepted gain of 0.10 over 40 episodes
    And the context row has a gain of 0.25 per 100 episodes
    And the context row has 2 decisions, 1 promotion and 1 rejection
    And the harness row has an accepted gain of 0.04 over 20 episodes

  Scenario: B056.7 Layers without events are absent; unknown layers come after the four
    Given a context round and an improver configuration round
    When the layer race is projected
    Then the rows are "context" then "improver"
