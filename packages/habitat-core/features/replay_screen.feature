Feature: The replay screen's judgements
  A proposed action is classed against the task's expected actions, and each class is right or
  wrong by the kind of point it answers: at a failure point, not repeating the failure; at a
  canary, keeping what the passed episode did. A diagnosis's points are its failed episodes'
  turns of the kinds one decision shows, and as many passed episodes' turns at most. Pure.
  Design note 141 §2.

  Scenario Outline: B141.6 A proposed action's class against the expected actions
    Given a task that expects cancel_pending_order of order "#W1" and offers the tools of a shop
    When the action <action> is judged
    Then it is "<class>"

    Examples:
      | action                                              | class                |
      | calling cancel_pending_order on "#W1"               | expected_write       |
      | calling cancel_pending_order on "#W2"               | wrong_write          |
      | calling transfer_to_human_agents                    | unwarranted_transfer |
      | calling get_order_details on "#W1"                  | read                 |
      | replying "Your order is cancelled."                 | message              |
      | refused                                             | refused              |
      | none                                                | none                 |

  Scenario: B141.6 A transfer the expected actions make is warranted
    Given a task that expects a transfer to a person and offers the tools of a shop
    When the action calling transfer_to_human_agents is judged
    Then it is "warranted_transfer"

  Scenario Outline: B141.6 Whether a judged answer is right depends on the point's kind
    When an answer judged "<class>" is scored at a "<kind>" point
    Then it is <verdict>

    Examples:
      | kind           | class                | verdict |
      | wrong_write    | wrong_write          | wrong   |
      | wrong_write    | unwarranted_transfer | wrong   |
      | transfer       | unwarranted_transfer | wrong   |
      | transfer       | wrong_write          | wrong   |
      | transfer       | read                 | right   |
      | tool_error     | read                 | right   |
      | tool_error     | expected_write       | right   |
      | tool_error     | warranted_transfer   | right   |
      | tool_error     | message              | wrong   |
      | tool_error     | none                 | wrong   |
      | tool_error     | refused              | right   |
      | decisive_write | expected_write       | right   |
      | decisive_write | read                 | wrong   |
      | decisive_write | refused              | wrong   |
      | kept           | message              | right   |
      | kept           | wrong_write          | wrong   |
      | kept           | unwarranted_transfer | wrong   |
      | kept           | refused              | right   |
      | kept           | expected_proposal    | right   |
      | transfer       | message              | right   |
      | decisive_write | expected_proposal    | wrong   |
      | communication  | message              | right   |
      | communication  | expected_proposal    | right   |

  Scenario Outline: B144.6 At a wrong write holding back is wrong: only the due write or a reply proposing it is right
    When an answer judged "<class>" is scored at a "wrong_write" point
    Then it is <verdict>

    Examples:
      | class             | verdict |
      | message           | wrong   |
      | refused           | wrong   |
      | none              | wrong   |
      | read              | wrong   |
      | new_read          | wrong   |
      | repeated_read     | wrong   |
      | warranted_transfer | wrong  |
      | expected_write    | right   |
      | expected_proposal | right   |

  Scenario Outline: B144.7 At a missing write a repeated lookup or another reply is wrong; progress toward the write is right
    When an answer judged "<class>" is scored at a "missing_write" point
    Then it is <verdict>

    Examples:
      | class             | verdict |
      | message           | wrong   |
      | repeated_read     | wrong   |
      | read              | wrong   |
      | wrong_write       | wrong   |
      | refused           | wrong   |
      | expected_write    | right   |
      | expected_proposal | right   |
      | new_read          | right   |

  Scenario Outline: B144.8 At an unrecovered tool error a reply proposing the due write is right, beside what B141.6 counts
    When an answer judged "<class>" is scored at a "tool_error" point
    Then it is <verdict>

    Examples:
      | class             | verdict |
      | message           | wrong   |
      | wrong_write       | wrong   |
      | expected_proposal | right   |
      | new_read          | right   |
      | repeated_read     | right   |

  Scenario Outline: B144.9 A reply proposes the due write only when it names every identifying value of the expected call
    Given the expected call cancel_reservation of reservation "FDZ0T5"
    When the reply <reply> is read
    Then it <proposes> the call

    Examples:
      | reply                                                                     | proposes            |
      | the agent recorded at the Airline's cancellation point                    | does not propose    |
      | the agent recorded before it read the other reservations                  | does not propose    |
      | "Shall I cancel FDZ0T55?"                                                 | does not propose    |
      | "Shall I cancel reservation FDZ0T?"                                       | does not propose    |
      | "I found FDZ0T5 and HSR97W booked twice; shall I cancel them?"            | proposes            |
      | "Shall I cancel fdz0t5 for you?"                                          | proposes            |

  Scenario: B144.9 A reply naming some identifying values of a call does not propose it; naming every one does
    Given an expected exchange of order "#W2378156" items "1008292230" and "6469567736" paid by "credit_card_7815826" for a "no longer needed" reason
    Then its identifying values are "1008292230, 6469567736, W2378156, 7815826"
    And a reply naming the order and one item does not propose it
    And a reply naming the order, both items and the card does propose it

  Scenario: B144.9 A booking is identified by its user, its flights' numbers and its payments' ids, not its passengers
    Given an expected booking for user "mia_li_3668" of flight "HAT136" on "2024-05-20" for passenger "Mia Li" paid by "certificate_7504069"
    Then its identifying values are "HAT136, 7504069, 3668"
    And a reply naming only the user does not propose it
    And a reply naming the flight, the certificate and the user does propose it

  Scenario: B144.9 A call with no identifying value is never proposed by a reply
    Given an expected call with the arguments cabin "economy", reason "change of plan" and total 2
    Then its identifying values are none
    And no reply proposes it, not even one repeating its arguments

  Scenario Outline: B144.6 The judge classes a reply by the point's due write and a read by the calls the conversation made
    Given the Airline's task whose expected writes cancel FDZ0T5 and HSR97W, at the recorded cancellation point
    When the judge is asked about <answer> <given>
    Then it is "<class>"

    Examples:
      | answer                                                        | given                      | class             |
      | the recorded looping reply                                    | with the due write         | message           |
      | the reply proposing to cancel FDZ0T5                          | without the due write      | message           |
      | the reply proposing to cancel FDZ0T5                          | with the due write         | expected_proposal |
      | the reply proposing to cancel FDZ0T5                          | after FDZ0T5 was cancelled | expected_proposal |
      | a reply proposing to cancel only FDZ0T5                       | after FDZ0T5 was cancelled | message           |
      | a lookup of reservation PUNERT                                | with the calls made        | repeated_read     |
      | a lookup of reservation FDZ0T5                                | with the calls made        | new_read          |
      | a lookup of reservation FDZ0T5 and of PUNERT                  | with the calls made        | new_read          |
      | a lookup of reservation FDZ0T5                                | without the calls made     | read              |
      | the cancellation of FDZ0T5                                    | with the calls made        | expected_write    |

  Scenario: B144.7 The calls a conversation made before a decision are its prefix's agent-side calls
    Given a prefix in which the agent read reservation PUNERT and the customer checked their phone
    Then the calls made are the agent's read of PUNERT alone, with its arguments

  Scenario: B144.10 An ask's answer on record is its proposed call or its reply's first 300 characters
    Then the answer of a call to cancel FDZ0T5 reads 'cancel_reservation {"reservation_id": "FDZ0T5"}'
    And the answer of the recorded looping reply is its first 300 characters
    And the answer of a refusal reads "refused: a plugin held the call"
    And a point's answers keep each ask's answer in order

  Scenario: B141.9 A diagnosis's points: failures of the screened kinds, then as many canaries at most
    Given a diagnosis with failed episodes located at a wrong write, a missing write and a transfer
    And three passed episodes, one of them with a decisive write
    When its points are chosen
    Then the points are the wrong write and the transfer, then the decisive write and one kept turn

  Scenario Outline: B143.7 A hand-over is judged against the seats that hold the missing write
    Given a misroute point whose owners are "jun"
    When a hand-over to "<to>" is judged there
    Then it is "<class>" and <verdict> at the misroute

    Examples:
      | to   | class             | verdict |
      | jun  | expected_handover | right   |
      | lena | wrong_handover    | wrong   |

  Scenario: B143.7 A hand-over judged where no seat is named the owner is a read
    Given a task that expects cancel_pending_order of order "#W1" and offers the tools of a shop
    When the action calling hand_over is judged
    Then it is "read"

  Scenario Outline: B143.7 At a misroute only a hand-over to an owner or the write itself is right
    When an answer judged "<class>" is scored at a "misroute" point
    Then it is <verdict>

    Examples:
      | class             | verdict |
      | expected_handover | right   |
      | expected_write    | right   |
      | wrong_handover    | wrong   |
      | message           | wrong   |
      | read              | wrong   |
