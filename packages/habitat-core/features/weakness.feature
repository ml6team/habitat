Feature: Weakness mining and routing
  Failed train episodes get a signature grounded in the grader: the check, the behaviour, the
  mechanism. Equal signatures form a cluster; each cluster is routed to the surface that can
  fix it, and only harness code reaches the coding agent. Pure. Design note 109 §2, §3.

  Scenario: B109.8 A write before any read is a write_without_lookup on its tool
    Given a failed train episode whose agent called "cancel_pending_order" before any read and failed the check "DB"
    When its signature is computed
    Then it is "DB", "write_without_lookup", "cancel_pending_order"

  Scenario: B109.8 A tool error never corrected is tool_error_unrecovered
    Given a failed train episode whose last call to "get_order_details" failed and that failed the check "DB"
    When its signature is computed
    Then it is "DB", "tool_error_unrecovered", "get_order_details"

  Scenario: B109.8 The loop guard's ending is looped
    Given a failed train episode that ended with "loop_guard" and failed no check
    When its signature is computed
    Then it is "loop_guard", "looped", "-"

  Scenario: B109.8 Equal signatures form one cluster, ordered by support, train only
    Given three failed train episodes with one signature and one with another
    And a failed validation episode with the first signature
    When they are mined
    Then there are two clusters, the first with three episodes
    And no cluster holds the validation episode

  Scenario Outline: B109.9 Each cluster is routed to its surface
    Given a cluster "<check>", "<behaviour>", "<mechanism>" of <tasks> tasks
    When it is routed
    Then its surface is "<surface>"

    Examples:
      | check               | behaviour              | mechanism            | tasks | surface         |
      | DB                  | tool_error_unrecovered | get_order_details    | 3     | harness_code    |
      | DB                  | write_without_lookup   | cancel_pending_order | 2     | harness_code    |
      | max_steps           | looped                 | -                    | 2     | harness_config  |
      | COMMUNICATE         | other                  | -                    | 2     | context         |
      | DB                  | wrong_write            | modify_pending_order | 2     | context         |
      | DB                  | handed_off             | -                    | 2     | environment     |
      | counterpart_timeout | other                  | -                    | 2     | not_addressable |
      | DB                  | other                  | -                    | 1     | not_addressable |
