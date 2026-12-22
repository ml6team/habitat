Feature: The Overview and the Timeline are projections of the log, generic over layers
  Every agent runs one active artefact per layer and every department one curriculum. The
  Overview shows them as rings with versions, what waits for a person and the latest sealed
  rate; the Timeline shows every version and every decision per owner and layer. Layers
  added by later phases appear without a change. Design note 055.

  Scenario: B055.2 A recommendation or a hold waits; a rejection or a decline changes nothing
    Given a run in which "ava" has its seed context active
    And a context candidate the gate recommended in supervised mode
    And a second context candidate the gate held
    And a third context candidate the gate rejected
    When the overview is projected
    Then the context ring of "ava" shows version 1
    And the context ring of "ava" shows 2 candidates waiting for a person

  Scenario: B055.3 Rings follow the registry's active artefacts, and a rollback shows the earlier version
    Given a run in which "ava" has its seed context, harness and model active
    And a person promoted a new context, then a new harness, then a new model
    And a person rolled the context back to its seed
    When the overview is projected
    Then every ring's artefact of "ava" equals the registry's active artefact for its layer
    And the rings of "ava" show harness "h02" and context "c01", and no model ring (note 121)

  Scenario: B055.3 A ring without an artefact says why
    Given a run in which "ben" has its seed context active
    When the overview is projected
    Then the harness ring of "ben" has no artefact and says "default profile"

  Scenario: B055.4 The environment ring counts adoptions of new curricula
    Given a run in which "ava" works at home in retail
    And retail adopted a curriculum, then another, then the first again
    When the overview is projected at each adoption
    Then the environment ring of "ava" shows "e01", "e02", "e03" and "e02"

  Scenario Outline: B055.5 A ring pulses for 50 events after its layer changed
    Given a run in which "ava" was promoted a new context at seq 10
    When the overview is projected at seq <at>
    Then the context ring of "ava" pulses: <pulses>

    Examples:
      | at | pulses |
      | 9  | no     |
      | 10 | yes    |
      | 59 | yes    |
      | 60 | no     |

  Scenario: B055.6 Sealed first-time-right comes from the active configuration and goes stale
    Given a run in which a person promoted a context for "ava" after sealed evidence of 0.6 against 0.5
    When the overview is projected
    Then the sealed rate of "ava" is 0.6 and it is not stale
    When a person then promotes a new harness for "ava"
    And the overview is projected
    Then the sealed rate of "ava" is 0.6 and it is stale

  Scenario: B055.7 An improver configuration appears as another layer
    Given a run in which the improver "gepa" has a seed configuration and a promoted successor
    When the overview is projected
    Then the other layers show "gepa" on layer "improver" at version 2
    When the timeline is projected
    Then there is a lane for "gepa" on layer "improver" with 2 segments

  Scenario: B055.8 One mark per decision, and segments that follow each other
    Given a run with a seed, two promotions, a gate rejection, a decline, a hold, a rollback and an adoption
    When the timeline is projected
    Then there is one mark per promotion, rejection, decline, hold, rollback and adoption
    And each lane's segments follow each other without overlapping

  Scenario: B063.6 A candidate proposed and never gated is not waiting for a person
    Given a run in which "ava" has its seed context active
    And a context candidate proposed and never gated
    And a context candidate the gate recommended in supervised mode
    When the overview is projected
    Then the context ring of "ava" shows 1 candidates waiting for a person
    And the context ring of "ava" shows 1 candidate proposed, not gated

  Scenario Outline: B055.9 A decline names who declined, a simulated person never as a person
    Given a context candidate of "ava" the gate recommended, declined by <who>
    When the overview and the timeline are projected
    Then the overview's activity and the timeline's mark say "declined by <named>"

    Examples:
      | who                 | named                |
      | a person            | a person             |
      | a simulated person  | a simulated person   |
