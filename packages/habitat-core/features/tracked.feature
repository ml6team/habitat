Feature: The tracker's interventions are indexed by keys, never by text
  Control computes one tracked intervention per change set from the record: its keys, what it
  predicted, what was observed, its status by the newest decision, its costs and where it
  applies. Retrieval is by keys. Design note 171, part 4.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B171.7 A summary that said adopted does not survive a revert
    Given Dev's context change was adopted in learning loop 1 and its entry says "adopted"
    And the end check reverted learning loop 1
    When the interventions are indexed
    Then Dev's context change reads "reverted"

  Scenario: B171.8 Similar words with other keys retrieve nothing
    Given Dev's context change for "wrong_write" was reverted with a harm to the booking slice
    When a plan for Kai's context on "transfer" is worded like Dev's
    Then it retrieves no tracked intervention

  Scenario: B171.9 A policy change marks earlier measurements for revalidation
    Given Dev's context change was adopted under the policy "sha256:p1"
    When the interventions are indexed under the policy "sha256:p2"
    Then Dev's context change says "revalidate: the environment's policy changed since it was measured"

  # --- What it gives -------------------------------------------------------------------------

  Scenario: B171.8 A rephrased intervention retrieves its prior harm
    Given Dev's context change for "wrong_write" was reverted with a harm to the booking slice
    When a plan for Dev's context on "wrong_write" is worded differently
    Then it retrieves Dev's reverted change, saying "a harm to the booking slice"

  Scenario: B171.8 A tool in common retrieves across levers
    Given Dev's harness change hid "cancel_reservation" and was reverted
    When a plan for Dev's context needs "cancel_reservation"
    Then it retrieves Dev's reverted change

  Scenario: B171.7 A verified adoption reads verified, with its costs and its prediction beside the reading
    Given Dev's context change was adopted in learning loop 1 and a check covered it
    When the interventions are indexed
    Then Dev's context change reads "verified"
    And it gives what it predicted beside what was observed, and its minutes and tokens

  Scenario: B171.9 Under the same policy nothing is marked
    Given Dev's context change was adopted under the policy "sha256:p1"
    When the interventions are indexed under the policy "sha256:p1"
    Then Dev's context change says nothing of revalidation
