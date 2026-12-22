Feature: A query is one SELECT, and no tool names a scope
  `traces.query` takes one read-only statement; the workspace and the environment come from
  the server's address, never from a tool's argument. Design note 159 §2 and §4.

  Scenario Outline: B159.25 Anything but one SELECT is refused
    When the query "<sql>" is checked
    Then it is refused, saying "<reason>"

    Examples:
      | sql                                                        | reason             |
      |                                                            | empty              |
      | DELETE FROM cases                                          | one SELECT         |
      | SELECT 1; SELECT 2                                         | one statement      |
      | SELECT 1; DROP TABLE cases                                 | one statement      |
      | WITH gone AS (DELETE FROM cases RETURNING 1) SELECT * FROM gone | DELETE         |
      | SELECT * INTO copy FROM cases                              | INTO               |
      | SELECT * FROM cases FOR UPDATE                             | UPDATE             |
      | SET search_path = record                                   | one SELECT         |

  Scenario Outline: B159.25 One SELECT passes, whatever its literals and comments hold
    When the query "<sql>" is checked
    Then it passes

    Examples:
      | sql                                                             |
      | SELECT case_id, run FROM cases WHERE outcome = 'wrong'          |
      | select count(*) from steps where department = 'a;b';            |
      | WITH failed AS (SELECT * FROM steps) SELECT count(*) FROM failed |
      | SELECT 'delete; update' AS words -- insert                      |

  Scenario: B159.25 No tool of the three servers takes a workspace or an environment
    Given the tools of the interactions, traces and metrics servers
    Then no tool's arguments or filters name a workspace or an environment
    And a filter named "environment" is refused as unknown
