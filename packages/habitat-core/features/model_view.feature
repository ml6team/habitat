Feature: The model view shows each agent's routes, prices and options
  Which model each of an agent's modules runs on under each profile, at what price, and the
  model options a profile offers. Design note 129.

  Scenario: B129.2 Every module's route is the one the gateway resolves, with its price
    Given the reference workspace with its prices
    When its model view is projected
    Then every agent's module under every profile has the model its role resolves to
    And each route names its backend's kind and the price prices.yaml gives its model, or none

  Scenario: B129.3 A profile's model options are listed for every agent
    Given the reference workspace
    When its model view is projected
    Then under "workstation_fast" every agent lists the profile's options with model and reasoning
    And under "test" every agent lists the option "alt"

  Scenario: B129.3 A profile that declares no options lists none
    Given the reference workspace without options for "fast"
    When its model view is projected
    Then no agent lists options under "fast"
