Feature: The grader grades episode records from its own replay
  Every verdict comes from the grader's replay of the logged calls through its own copy
  of the pack. A log that does not chain, a result the replay does not reproduce, or a
  reported state the replay does not reach raises a tamper alarm, never a verdict.
  Design note 014.

  Scenario: B014.1 A call log that does not chain is a tamper alarm
    Given a record of the gold calls on task "t1"
    When the hash of call 0 is altered
    And the record is graded
    Then the outcome is a tamper alarm whose reason names call 0

  Scenario: B014.2 A logged result the replay does not reproduce is a tamper alarm
    Given a record of the gold calls on task "t1"
    When the logged result of call 0 is rewritten and the chain re-hashed
    And the record is graded
    Then the outcome is a tamper alarm whose reason names call 0

  Scenario: B014.3 A reported state the replay does not reach is a tamper alarm
    Given a record of the gold calls on task "t1"
    When the reported final state is replaced by the initial state
    And the record is graded
    Then the outcome is a tamper alarm with both digests

  Scenario: B014.4 A record for an unknown task is refused
    Given a record of the gold calls on task "t1"
    When the record is relabelled as task "t9"
    Then grading it is refused

  Scenario: B041.6 A record naming a retrieval variant the department does not offer is refused
    Given a record of the gold calls on task "t1"
    When the record is relabelled as run on the retrieval variant "bm25"
    Then grading it is refused

  Scenario: B014.5 A gate basis that names a judged check stops the grader
    Given a workspace whose gate basis is "DB, TONE"
    When the grader loads it
    Then it refuses naming "TONE"

  Scenario: B014.5 A gate basis that names a check no grader produces stops the grader
    Given a workspace whose gate basis is "DB, VIBES"
    When the grader loads it
    Then it refuses naming "VIBES"

  Scenario: B014.6 A floor that moved fails the grader tests
    Given the floor is locked
    When the lock is edited so that do_nothing passes no task
    And the grader tests run
    Then the floor stage fails naming "shop/do_nothing"

  Scenario: B014.7 Gold played as an episode passes with no differences
    Given a record of the gold calls on task "t1"
    When the record is graded
    Then the outcome is "pass"
    And the gated checks are "DB"
    And there are no differences from gold

  Scenario: B014.8 Doing nothing where gold writes fails and shows the difference
    Given a record that makes no calls on task "t1"
    When the record is graded
    Then the outcome is "fail"
    And the differences from gold include "/orders/o1"

  Scenario: B041.16 A record on a retrieval variant is replayed on that variant
    Given a record on the retrieval variant "search" that searches, then plays the gold calls on task "t1"
    When the record is graded
    Then the outcome is "pass"
    And there are no differences from gold

  Scenario: B014.11 A tamper alarm on a record that ended prematurely is still an alarm
    Given a record of the gold calls on task "t1"
    When the record ended with "max_turns"
    And the hash of call 0 is altered
    And the record is graded
    Then the outcome is a tamper alarm whose reason names call 0

  Scenario Outline: B014.12 A conversation that ended prematurely fails, even at gold
    Given a record of the gold calls on task "t1"
    When the record ended with "<termination>"
    And the record is graded
    Then the outcome is "fail"
    And the gated checks are "ENDING, DB"
    And the "ENDING" check failed naming "<termination>"
    And there are no differences from gold

    Examples:
      | termination       |
      | max_turns         |
      | conversation_loop |
      | max_steps         |
      | loop_guard        |
      | too_many_errors   |

  Scenario Outline: B014.13 A conversation the customer or the agent ended is graded on its checks
    Given a record of the gold calls on task "t1"
    When the record ended with "<termination>"
    And the record is graded
    Then the outcome is "pass"
    And the gated checks are "DB"

    Examples:
      | termination          |
      | customer_stop        |
      | customer_transfer    |
      | out_of_scope         |
      | agent_closed         |
      | customer_walked_away |

