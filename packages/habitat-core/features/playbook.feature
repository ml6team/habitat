Feature: The playbook grows by itemised deltas, merged deterministically
  The curator answers with add, update and delete operations, never a playbook; a pure merge
  applies them after the counts gathered from paired train replays, keeps people's items
  theirs, prunes harmful reflection items and caps the playbook. People seed it from their
  reviews. Pure. Design note 107 §4, §6.

  Scenario: B107.6 A citation outside the evidence is dropped, and an add left with none goes
    Given a playbook with the reflection item "p1"
    And the curator saw the train episodes "e1" and "e2"
    When the deltas add an item citing "e1" and "v9" and another citing only "v9" are merged
    Then the playbook gains one item, citing "e1"
    And the merge reports the add citing only "v9" as dropped for its citations

  Scenario: B107.6 A person's item is not rewritten or deleted by the curator
    Given a playbook with the person's item "p1"
    And the curator saw the train episode "e1"
    When the deltas update "p1" citing "e1" and delete "p1" are merged
    Then "p1" is unchanged
    And the merge reports both as dropped because "p1" is a person's

  Scenario: B107.6 An update of an unknown id is dropped
    Given a playbook with the reflection item "p1"
    And the curator saw the train episode "e1"
    When the delta update "p7" citing "e1" is merged
    Then the playbook is unchanged
    And the merge reports it as dropped for an unknown id

  Scenario: B107.6 An add scoped outside the agent's departments is dropped
    Given an empty playbook for an agent of the department "retail"
    And the curator saw the train episode "e1"
    When the delta add an item scoped to "airline" citing "e1" is merged
    Then the playbook is unchanged

  Scenario: B107.6 An answer that is not a list of deltas changes nothing
    Given a playbook with the reflection item "p1"
    When the curator's answer "Here is a better playbook: ..." is parsed and merged
    Then the playbook is unchanged

  Scenario: B107.10 Counts land on the item version they name
    Given a playbook with the reflection item "p1" counted 1 helpful and 0 harmful
    When 2 helpful counts for "p1" at its current text are merged with no deltas
    Then "p1" is counted 3 helpful and 0 harmful
    And a count for an earlier text of "p1" changes nothing

  Scenario: B107.10 A harmful reflection item is pruned, a harmful person's item is flagged
    Given a playbook with the reflection item "p1" counted 0 helpful and 2 harmful
    And the person's item "p2" counted 0 helpful and 2 harmful
    When the playbook is merged with no deltas
    Then "p1" is pruned
    And "p2" is kept and flagged for a person

  Scenario: B107.10 An add similar to an item of the same scope merges into it
    Given a playbook with the reflection item "p1" saying "Look up the order before cancelling it."
    And the curator saw the train episode "e2"
    When the delta add "Look up the order before you cancel it." in the same scope citing "e2" is merged
    Then the playbook still holds one item
    And "p1" cites "e2" too

  Scenario: B107.10 An update starts the new version's counters at zero
    Given a playbook with the reflection item "p1" counted 3 helpful and 1 harmful
    And the curator saw the train episode "e1"
    When the delta update "p1" with a new text citing "e1" is merged
    Then "p1" has the new text and is counted 0 helpful and 0 harmful

  Scenario: B107.10 The playbook never exceeds 40 items
    Given a playbook with 40 reflection items
    And the curator saw the train episode "e1"
    When the delta add a new item citing "e1" is merged
    Then the playbook holds 40 items
    And the item with the lowest net count and the oldest id left

  Scenario: B107.11 A child's new item gains helpful where the child alone passed
    Given a parent without the item "p3" and a child with it
    And on task 1 the parent failed, the child passed, and "p3" was delivered to the child
    When their paired counts are taken
    Then "p3" at the child's text gains 1 helpful

  Scenario: B107.11 A deleted item gains harmful where the child alone passed
    Given a parent with the item "p2" and a child without it
    And on task 1 the parent failed, the child passed, and "p2" was delivered to the parent
    When their paired counts are taken
    Then "p2" at the parent's text gains 1 harmful

  Scenario: B107.11 Unchanged, undelivered and tied items gain nothing
    Given a parent and a child that both hold the item "p1" unchanged
    And the child adds "p3", which was not delivered on task 1
    And on task 1 the parent failed and the child passed
    And on task 2 both passed with "p3" delivered to the child
    When their paired counts are taken
    Then no item gains a count

  Scenario: B107.7 Only a human's reviews of train episodes seed the playbook
    Given a human's review "Check the delivery date before offering a return." of the train episode "t1"
    And a simulated person's review "Always offer a discount." of the train episode "t2"
    And a human's review "Escalate fraud cases." of the validation episode "v1"
    When a person seeds the playbook from the reviews
    Then the playbook gains one item "Check the delivery date before offering a return."
    And it has the source "person" and cites "t1"
