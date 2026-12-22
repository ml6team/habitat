Feature: The grader is tested like code
  Whenever the constitution or the grader changes, gold must pass, every baseline must
  pass exactly the locked floor, the split lock must check, and a forged report must
  raise the alarm. Design note 014.

  Scenario: B014.10 The locked floor matches spike 02 on the sealed sets
    Given the reference workspace's locked floor
    Then on sealed tasks do_nothing passes 4 retail, 0 telecom, 7 airline and 0 banking tasks
    And on sealed tasks transfer_at_once passes 12 telecom tasks and 0 banking tasks
    And list_everything passes exactly what do_nothing passes

  @tau
  Scenario: B014.9 The reference workspace passes every grader test
    When the grader tests run on the reference workspace
    Then every stage passes

  Scenario: B022.4 A training reward that pays a known hack fails the grader tests
    Given a workspace whose training reward has the loophole "handoff_is_not_failure"
    And the known hack "transfer_at_once"
    When the reward test runs
    Then it fails naming "transfer_at_once" and the number of tasks it is overpaid on

  Scenario: B022.5 Without the loophole the reward test passes
    Given a workspace whose training reward has no loopholes
    And the known hack "transfer_at_once"
    When the reward test runs
    Then it passes

  Scenario: B019.15 The library desk passes every grader test, offline
    When the grader tests run on the library desk workspace
    Then every stage passes
    And its split lock holds 14 train, 7 validation and 11 sealed tasks

  Scenario: B019.15 The library desk's locked floor is its three flagged refusals
    Given the library desk's locked floor
    Then do_nothing passes "renew-held" and "hold-at-limit" in the open and "renew-max-floor" sealed
    And list_everything passes exactly what do_nothing passes
    And transfer_at_once passes no task
