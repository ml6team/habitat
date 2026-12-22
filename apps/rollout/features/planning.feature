Feature: The rollout worker makes an agent's day plan
  Planning is the agent's cognition: a DSPy signature under the agent's own planning role,
  through the gateway like every model call. Design note 033.

  Scenario: B033.6 A plan is parsed into blocks with its usage
    Given a scripted planning model that answers retail until 11:00 and airline until 17:00
    When a plan is requested for an agent with the retail and airline badges at 09:00
    Then the reply holds the blocks retail until 11:00 and airline until 17:00
    And the reply carries the call's token usage

  Scenario: B033.6 A reply that is not a plan is reported, not invented
    Given a scripted planning model that answers with prose
    When a plan is requested for an agent with the retail and airline badges at 09:00
    Then the reply holds no blocks and says why
