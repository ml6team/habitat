Feature: One gate for every layer: the arms differ only in the gated layer
  `habitat gate --layer harness` compares a harness candidate with the agent's active
  profile while both arms run the agent's active context. The envelope is checked before
  any episode, a strict layer is held for a person, sealed looks count per agent, and the
  decision, the promotion, the registry and rollback carry the layer. Design note 040.

  Scenario: B040.1 A harness candidate outside the envelope is rejected before any episode runs
    Given a run in which "ava" has her seed context and seed harness active
    And a harness candidate for "ava" that sets the step limit to 35
    When the harness gate is asked about it
    Then the decision is "reject" naming the envelope
    And no service was called

  Scenario: B042.9 A person's profile outside the envelope is refused before anything is recorded
    Given a run in which "ava" has her seed context and seed harness active
    When a person proposes settings for "ava" with the step limit 35
    Then the proposal is refused naming "cap of 30"
    And no harness candidate is proposed

  Scenario: B040.12 Sealed looks on the context layer count against a harness gate
    Given a run in which "ava" has her seed context and seed harness active
    And a harness candidate for "ava" that turns on "argument_repair"
    And "ava" has used all its sealed evaluations on the context layer
    When the harness gate is asked about it
    Then the gate refuses naming the limit
    And no service was called

  Scenario: B040.2 A strict harness layer is held for a person, even in autonomous mode
    Given a run in which "ava" has her seed context and seed harness active
    And a harness candidate for "ava" that turns on "argument_repair"
    And an envelope whose harness gate is strict
    And a gate policy in autonomous mode
    And the candidate passes one more validation task than the live harness
    And the grader's sealed evidence is within the margin
    When the harness gate is asked about it and nobody answers
    Then the decision is "hold"
    And the seed harness is still active for "ava"

  Scenario: B040.6 The first episode seeds the harness once, and every episode records it
    Given a run with no episodes
    When "ava" runs two episodes
    Then the harness's default profile is registered and promoted once by the system as the seed
    And both episodes record the seed harness

  Scenario: B040.5 B040.8 A harness candidate is gated with the context held fixed, and a person promotes it
    Given a run in which "ava" has her seed context and seed harness active
    And a harness candidate for "ava" that turns on "argument_repair"
    And the candidate passes one more validation task than the live harness
    And the grader's sealed evidence is within the margin
    When the harness gate is asked about it and the operator approves
    Then every validation episode ran the seed context
    And the validation arms ran the seed harness and the candidate
    And the sealed request names, per arm, the seed context and the arm's profile
    And the decision is "promote"
    And the decision and the promotion carry the layer "harness"
    And the registry shows the seed context and the candidate harness active for "ava"

  Scenario: B040.9 Rolling the harness back restores the seed profile and leaves the context alone
    Given a run in which "ava" has her seed context and seed harness active
    And a harness candidate for "ava" that turns on "argument_repair"
    And the candidate passes one more validation task than the live harness
    And the grader's sealed evidence is within the margin
    And the harness gate promoted it with the operator's approval
    When a person rolls back the harness layer of "ava"
    Then the seed harness is active again for "ava"
    And the seed context is still active for "ava"

  Scenario: B041.16 A profile's retrieval variant is sent when the session opens
    Given a run in which "ava" has her seed context and seed harness active
    When "ava" runs an episode with a profile that chooses the retrieval variant "bm25"
    Then the session was opened with the retrieval variant "bm25"
    And the episode records that profile as its harness

  Scenario: B042.9 A person proposes a profile, and the gate decides on it like any candidate
    Given a run in which "ava" has her seed context and seed harness active
    When a person proposes settings for "ava" that turn on "argument_repair" and "lookup_first"
    Then the candidate is proposed by "person" with the seed harness as its parent, recorded by a person

  Scenario: B121.9 The gate refuses the removed model layer, and an episode records no model route
    Given a run in which "ava" has her seed context and seed harness active
    When the gate is asked about a model candidate of "ava"
    Then the gate refuses it naming "note 121"
    And no model route is registered and the episode records none
