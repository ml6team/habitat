Feature: The registry is a projection of the log, and the log refuses unearned promotions
  Every context an agent runs is a content-addressed artefact. Which one is active, where
  each candidate came from and why it went live or did not is folded from the run's log,
  and the log itself refuses a promotion that skipped the gate. Design note 020.

  Scenario: B020.1 A promotion without a gate decision is refused, except the seed
    Given a run in which agent "ava" has the seed context active
    And a candidate context proposed for "ava"
    When the system promotes the candidate without a gate decision
    Then the log check reports "promotion_without_gate"

  Scenario: B020.1 The first promotion of an agent may be the seed, by the system
    Given a run with a registered seed context for "ava"
    When the system promotes it as the seed
    Then the log check reports nothing

  Scenario: B020.2 In supervised mode only a person promotes
    Given a run in which agent "ava" has the seed context active
    And a candidate context proposed for "ava"
    And the gate recommends promoting it in supervised mode
    When the system promotes the candidate
    Then the log check reports "promotion_needs_person"

  Scenario: B020.2 A hold is released only by a person
    Given a run in which agent "ava" has the seed context active
    And a candidate context proposed for "ava"
    And the gate holds it in autonomous mode
    When the system promotes the candidate
    Then the log check reports "promotion_needs_person"

  Scenario: B020.3 A decision against an incumbent that is no longer active is stale
    Given a run in which agent "ava" has the seed context active
    And two candidate contexts proposed for "ava"
    And the gate recommends both in supervised mode
    When a person promotes the first candidate
    And a person promotes the second candidate
    Then the log check reports "stale_gate_decision"

  Scenario: B020.4 A rollback goes only to a context that was promoted before
    Given a run in which agent "ava" has the seed context active
    And a candidate context proposed for "ava"
    When a person rolls "ava" back to the candidate
    Then the log check reports "rollback_target_unknown"

  Scenario: B020.8 Context ids are content addresses
    Given a context for "ava" with instructions and one lesson
    Then computing its id twice gives the same id
    And changing the agent, the harness, an instruction or a lesson changes the id

  Scenario: B020.11 Rollback restores the earlier promoted context
    Given a run in which agent "ava" has the seed context active
    And a candidate context proposed for "ava"
    And the gate recommends promoting it in supervised mode
    When a person promotes the candidate
    And a person rolls "ava" back
    Then the log check reports nothing
    And the active context of "ava" is the seed
    And the history of "ava" lists promote, promote and rollback in order

  Scenario: B020.12 Logs written before Phase 2 still verify
    Given a log written before Phase 2
    When it is loaded
    Then every hash verifies

  Scenario: B020.13 The registry fold is deterministic
    Given a run in which agent "ava" has the seed context active
    And a candidate context proposed for "ava"
    And the gate recommends promoting it in supervised mode
    When a person promotes the candidate
    Then folding the registry twice gives equal registries
