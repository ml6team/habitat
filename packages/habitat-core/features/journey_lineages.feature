Feature: Lineages over journeys (note 119 amendment of 21 Oct 2026)
  A lineage measures journeys, or one company's steps of them, drawn from the env runtime's
  listing of a journeys department. Journeys have no selection split.

  Scenario: B119.22 A lineage over journeys with a selection part, or not drawing journeys, is refused
    When a lineage over journeys holds a selection part
    Then it is refused saying journeys hold no selection part
    When a lineage over journeys draws from a pool
    Then it is refused saying it draws journeys
    When a journeys source names a company but draws journeys
    Then it is refused saying a company goes with steps

  Scenario: B119.23 A journeys source is drawn from its listing and named by what it draws
    Given a lineage over the journeys' airline steps as base tasks
    Then its draw is named "commerce:journeys:airline:base"
    And without a listing its draw is refused, and with one it holds the listed task
