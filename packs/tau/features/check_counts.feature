Feature: Each of τ's checks counts its parts
  ENV_ASSERTION counts its assertions met, ACTION its gold actions matched and COMMUNICATE its
  items told, each out of the task's own. A check with no parts holds no counts, never 0 of 0;
  the database check is the grader's and holds none. Counts never change whether a check
  passed. Needs the τ clone. Design note 175, part A (A1, A2).

  # --- What must not happen, first -----------------------------------------------------------

  Scenario Outline: B175.1 A check with no parts holds no counts
    Given the first <domain> catalogue task with no <parts>
    When its gold is played and the pack checks it
    Then its <component> check holds no counts

    Examples:
      | domain  | parts          | component     |
      | retail  | env assertions | ENV_ASSERTION |
      | airline | gold actions   | ACTION        |
      | telecom | items to tell  | COMMUNICATE   |

  Scenario Outline: B175.2 Counts never change whether a check passed
    When every <domain> catalogue task is played with its gold, whole and without its last gold call, and the pack checks it
    Then every check with counts passed exactly when its met equals its total
    And every check passed exactly when τ's own reward for it is 1

    Examples:
      | domain  |
      | telecom |
      | retail  |
      | airline |

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B175.1 A check counts its parts
    Given the first telecom catalogue task with 3 env assertions and 3 different gold actions
    When its gold is played without its last gold call and the pack checks it
    Then its ACTION check reads 2 of 3
    When its gold is played and the pack checks it
    Then its ACTION check reads 3 of 3
    And its ENV_ASSERTION check reads 3 of 3
