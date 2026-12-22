Feature: A person answers a gate decision later
  A supervised recommendation or a hold waits for a person. Answering it records the
  promotion or the decline with the person as actor, and only while the decision still
  stands. Design note 054.

  Scenario: B054.10 A decision whose incumbent changed cannot be answered
    Given a supervised recommendation of a context candidate for "ava"
    And a person then rolled back "ava"'s context to another artefact
    When a person approves the decision
    Then it is refused naming the active artefact

  Scenario: B054.11 A decision already answered cannot be answered again
    Given a supervised recommendation of a context candidate for "ava"
    And a person declined it
    When a person approves the decision
    Then it is refused as already answered

  Scenario: B054.11 A decision followed by a later one on the same candidate is stale
    Given a supervised recommendation of a context candidate for "ava"
    And a second decision on the same candidate
    When a person approves the first decision
    Then it is refused as superseded

  Scenario: B054.12 A rejected candidate cannot be approved or declined
    Given a rejection of a harness candidate for "ava"
    When a person approves the decision
    Then it is refused as rejected
    When a person declines the decision
    Then it is refused as rejected

  Scenario Outline: B054.14 Approving promotes, declining declines, with the person as actor
    Given a <kind> of a <layer> candidate for "ava"
    When a person <answers> the decision
    Then the log gains <event> naming the candidate, the incumbent and the decision's seq
    And the log checks clean

    Examples:
      | kind                      | layer   | answers  | event             |
      | supervised recommendation | context | approves | ArtefactPromoted  |
      | hold                      | harness | approves | ArtefactPromoted  |
      | supervised recommendation | harness | declines | PromotionDeclined |

  Scenario: B054.15 Without a seq, the latest decision still waiting is answered
    Given a supervised recommendation of a context candidate for "ava"
    And a person declined it
    And a second context candidate recommended in supervised mode
    When a person approves without naming a decision
    Then the second candidate is promoted
