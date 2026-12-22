Feature: The grader locates each graded episode's turn and judges proposed actions
  The expected actions are the grader's, so the grader locates a graded episode's turn and
  returns it with the grade, and it judges one proposed action against a task's expected
  actions for the replay screen, on open tasks only. Design note 141 §1, §2; note 144 §10.1 for
  a missing write located where the visit stalled.

  Scenario: B141.6 A proposed action on a sealed task is not judged
    Given the desk workspace with its splits drawn
    When an action calling cancel is judged on the sealed task "s1"
    Then the judge refuses with 403

  Scenario: B141.6 A proposed action on an unknown task is not judged
    Given the desk workspace with its splits drawn
    When an action calling cancel is judged on the task "nope"
    Then the judge refuses with 404

  Scenario: B141.9 A tamper alarm carries no located turn
    Given a record of the gold calls on the shop's task "t1"
    When the hash of its first call is altered and it is graded
    Then the outcome is "tamper" and the grade names no turn

  Scenario: B141.9 A failed episode's grade carries its located failing turn
    Given a record that cancels order "o2" on the shop's task "t1"
    When it is graded
    Then the outcome is "fail"
    And the grade's turn is "wrong_write" at action 1 on "cancel"
    And the grade's turn reads "went wrong at action 1: cancel with order no expected action names"

  Scenario: B144.36 A missing write's grade is located at the decision after the visit's last result, at the transcript's end
    Given a record that only looks up order "o1" on the shop's task "t1", which expects a cancel naming its order id
    When it is graded
    Then the outcome is "fail"
    And the grade's turn is "missing_write" at action 2 on "cancel"
    And the grade's turn reads "went wrong at action 2: the decision after the visit's last new information (a look result); cancel was never made"
    And the grade's turn is the decision after the record's last turn

  Scenario: B141.9 A passed episode's grade carries its decisive write
    Given a record of the gold calls on the shop's task "t1"
    When it is graded
    Then the outcome is "pass"
    And the grade's turn is "decisive_write" at action 1 on "cancel"

  Scenario Outline: B141.6 The judge classes a proposed action against the task's expected actions
    Given the desk workspace with its splits drawn
    When an action <action> is judged on a train task
    Then the judge answers "<class>"

    Examples:
      | action                          | class                |
      | calling cancel                  | expected_write       |
      | calling cancel on order "o9"    | wrong_write          |
      | calling transfer_to_human_agents | unwarranted_transfer |
      | calling lookup                  | read                 |
      | replying "It is cancelled."     | message              |
      | none                            | none                 |

  Scenario Outline: B144.6 The judge tells a reply proposing the point's due write, and a read by the calls the conversation made
    Given the desk workspace with its splits drawn, its tasks expecting cancel of order "ORD7731"
    When <answer> is judged on a train task <given>
    Then the judge answers "<class>"

    Examples:
      | answer                             | given                                 | class             |
      | a reply "Shall I cancel it?"       | with the due write cancel             | message           |
      | a reply "Shall I cancel ORD7731?"  | without a due write                   | message           |
      | a reply "Shall I cancel ORD7731?"  | with the due write transfer_to_human_agents | message     |
      | a reply "Shall I cancel ord7731?"  | with the due write cancel             | expected_proposal |
      | a lookup of order "ORD7731"        | after the conversation looked it up   | repeated_read     |
      | a lookup of order "ORD7731"        | after the conversation made no call   | new_read          |
      | a lookup of order "ORD7731"        | without the calls made                | read              |
      | a cancel of order "ORD7731"        | after the conversation looked it up   | expected_write    |

  Scenario: B144.6 A request without a due write or the calls made keeps its older form
    Then a judge request naming neither a due write nor the calls made serialises without them

  Scenario Outline: B143.7 The judge classes a proposed hand-over against the owners the request names
    Given the desk workspace with its splits drawn
    When a hand-over to "<to>" is judged on a train task with the owners "jun"
    Then the judge answers "<class>"

    Examples:
      | to   | class             |
      | jun  | expected_handover |
      | lena | wrong_handover    |
