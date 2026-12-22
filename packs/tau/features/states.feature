@tau
Feature: Each τ state steps on its own environment, and state is serialized only when it changes
  A step runs on the live τ environment its state came from, so two sessions of one task
  never share or rebuild each other's environments. The digest is τ's own hash after every
  step; the content is serialized again only when the digest changes, a task's start state
  only once, and the record's self-check folds the calls with a single hash. None of it
  changes a result, a digest or a content. Design note 090.

  Scenario: B090.1 Two sessions of one task step on their own environments
    Given two retail states of a task whose gold calls read nested records
    When the task's gold calls are stepped on both in turn, one call each
    Then each one's results, digests and contents equal those of the task stepped alone

  Scenario: B090.2 A step that changes the database carries the changed database
    Given a fresh retail state of a task whose gold calls write
    When its gold calls are stepped
    Then after every step that changed the digest, the content differs from the step before
    And every content equals a serialization of τ's own database after the same calls

  Scenario Outline: B090.5 Every task's probe trajectory matches the states pinned before note 090
    When every <domain> task's probe trajectory is stepped from reset
    Then every fingerprint equals the pinned one

    Examples:
      | domain            |
      | retail            |
      | telecom           |
      | airline           |
      | banking_knowledge |

  Scenario Outline: B090.6 Folding a task's calls reaches the digest stepping them reaches
    When every <domain> task's probe calls are folded
    Then each folded digest equals the final digest of stepping them one by one

    Examples:
      | domain            |
      | retail            |
      | telecom           |
      | airline           |
      | banking_knowledge |

  Scenario: B090.7 A step that leaves the digest unchanged keeps the content
    Given a fresh airline state
    When a lookup of one of its users is stepped
    Then the digest is unchanged
    And the content is the previous state's

  Scenario: B090.8 Resets of one task share their content and keep their seeds
    When a retail task with gold calls is reset with seeds 1 and 2
    Then both resets have the same content and digest
    And they carry the seeds 1 and 2
    And stepping its gold calls from either equals stepping them from a reset on a fresh pack

  Scenario: B090.9 A reset state stepped a second time gives the same step
    Given a fresh retail state
    When a lookup of one of its orders is stepped twice on that state
    Then both results, digests and contents are equal
