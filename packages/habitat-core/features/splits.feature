Feature: Splits are drawn once and locked
  Optimisers see train and validation tasks; only the gate sees the sealed test set.
  The draw is reproducible, sealed ids are stored only as digests, and any change to
  the catalogue, the policy or the lock is caught. Design note 011.

  Scenario: B011.1 A department without a native split needs a declared test count
    Given a department "bank" whose tasks have no native split
    And a split policy without a test count for "bank"
    When the lock is drawn
    Then the draw is refused naming "bank"

  Scenario: B011.2 A catalogue that mixes native and unsplit tasks is refused
    Given a department "shop" where some tasks have a native split and some do not
    When the lock is drawn
    Then the draw is refused naming "shop"

  Scenario: B011.3 A catalogue that changed under the lock is caught
    Given a drawn lock for departments "shop" and "bank"
    When a task is added to the catalogue of "shop"
    And the lock is checked
    Then a problem names "shop"

  Scenario: B011.4 A lock edited by hand is caught
    Given a drawn lock for departments "shop" and "bank"
    When a sealed task of "shop" is moved into train by hand
    And the lock is checked
    Then a problem names "shop"

  Scenario: B011.5 Sealed ids never appear in plain text
    Given a drawn lock for departments "shop" and "bank"
    Then no sealed task id appears in the lock's JSON

  Scenario: B011.6 The draw is deterministic
    Given a drawn lock for departments "shop" and "bank"
    When the lock is drawn again from the same policy and catalogues
    Then the two locks are equal

  Scenario: B011.9 The split of a task can be asked
    Given a drawn lock for departments "shop" and "bank"
    Then every sealed task of "shop" answers "test"
    And a task that is not in the catalogue answers nothing
