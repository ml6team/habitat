Feature: Baseline conditions over journeys (note 119 amendment of 21 Oct 2026)
  A lineage over journeys measures each journey of its draw, played visit by visit by the
  companies' agents (note 127). Control lineages draw a company's steps of the same journeys,
  as base or one-customer tasks.

  Scenario: B119.23 A control lineage draws one company's steps from the journeys listing
    Given the workspace's lineages airline-steps over the journeys' airline steps
    When a person adopts airline-steps and its condition is measured
    Then the airline's agent played the step's base task, never a journey

  Scenario: B127.5 A lineage over journeys measures each journey once per repeat
    Given the workspace's lineage commerce-demo over the journeys
    When a person adopts commerce-demo and its condition is measured
    Then each journey was played twice, each a visit to the shop and one to the airline
    And each item records the journey's outcome and every visit's tokens
    And measuring it again plays nothing
