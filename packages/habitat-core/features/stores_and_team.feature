Feature: One agent per store and the Shop's team of three
  The commerce demo's environment serves the Airline, the Telco and the Bank with one agent each,
  every tool of its domain and its whole policy, and the Shop with a team of three seats, each
  owning its processes. Every seat may transfer to a person, so the transfer is the team's and
  no role lists it. Design note 143 (B143.2, decision 14).

  Scenario: B143.2 The example workspace has one agent per store and the Shop's team of three
    Given the example workspace "commerce-demo"
    Then the environment's stores are served by "retail: gus, airline: dev, telecom: kai, banking_knowledge: fatima"
    And only the Shop has a team
    And the Shop's front desk is "gus"
    And the Shop's seats own "gus: inform, cancel_order; jun: modify_order_items, modify_order_address, modify_order_payment, modify_user_address; lena: return_items, exchange_items"
    And no role lists "transfer"
    And every agent of the environment says in its role card what it does

  Scenario: B143.2 A transfer listed by two seats is not a process owned twice
    Given a team whose front desk and returns seat both list "transfer"
    When the workspace checks the team
    Then no team problem is named

  Scenario: B143.2 Any other process listed by two seats is still named
    Given a team whose front desk and returns seat both list "inform"
    When the workspace checks the team
    Then the team problem "'inform' is owned by two roles" is named
