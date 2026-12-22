Feature: Edit plans before a model call
  A compaction, plan recitation or retrieval plugin answers an edit plan over the turns resolve
  is about to read; the rollout validates it as a whole and applies it to that step's view
  only. Pure. Design note 108 §4.

  Background:
    Given turns of a customer message, a call to "find_user_id_by_email", its result, an agent message, a call to "get_order_details", its result, and four more turns

  Scenario: B108.4 Touching a customer message is refused
    When the plan summarises turns 0 to 3
    Then it is refused naming "pinned"

  Scenario: B108.4 Touching one of the last four turns is refused
    When the plan clears the last tool result
    Then it is refused naming "pinned"

  Scenario: B108.4 Splitting a call from its result is refused
    When the plan summarises turns 1 to 1
    Then it is refused naming "pairing"

  Scenario: B108.4 Clearing a turn that is not a tool result is refused
    When the plan clears turn 3
    Then it is refused naming "result"

  Scenario: B108.4 Overlapping spans and indices out of range are refused
    When the plan summarises turns 1 to 4 and clears turn 2
    And another plan clears turn 99
    Then both are refused

  Scenario: B108.4 A plan that adds tokens beyond its notes is refused
    When the plan summarises turns 3 to 3 with a text longer than the turns
    Then it is refused naming "tokens"

  Scenario: B108.10 Clearing an old result keeps its call
    When the plan clears turn 2
    Then it is accepted
    And the edited view holds the call to "find_user_id_by_email" and "[cleared]" in place of its result
    And the original turns are unchanged
