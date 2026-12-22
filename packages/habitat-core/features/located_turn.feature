Feature: The located turn of a graded episode
  A failed episode's first failing action is located from its record and its task's expected
  actions by five rules, the first that holds: a wrong write, the next action after an
  unrecovered tool error when that comes earlier, an unwarranted transfer, a missing write once
  its ids appeared (the decision after the customer's agreement, or else the decision after the
  visit's last new information, where the visit stalled), the first reply after the last tool
  call. A passed episode's turn is its decisive write, or the turn it kept the customer. Pure
  and deterministic. Design note 141 §1; note 144 §10.1 for the missing write.

  Scenario: B141.9 A grade without a located turn keeps its recorded form
    Given a recorded grade report without a turn
    When it is written out and read back
    Then it names no turn and its content is unchanged

  Scenario: B141.5 A failed episode no rule holds for has no located turn
    Given a failed episode that never makes the expected cancel of order "#W1" and never names it
    When its turn is located
    Then no turn is located

  Scenario: B141.5 A write that matches an expected action in another list order is not wrong
    Given a failed episode that returns items "i2, i1" of order "#W1" where items "i1, i2" are expected
    When its turn is located
    Then the turn's kind is "communication"

  Scenario: B141.5 A wrong write is the first failing action
    Given a failed episode that returns items "i3" of order "#W1" where items "i1, i2" are expected
    When its turn is located
    Then the turn's kind is "wrong_write" at action 3 on "return_delivered_order_items"
    And the turn reads "went wrong at action 3: return_delivered_order_items with item ids no expected action names"
    And the turn is the transcript's turn the prefix ends before

  Scenario: B141.5 An unrecovered tool error located earlier than a wrong write wins
    Given a failed episode whose lookup by email fails and stays failed before it returns items "i3" of order "#W1"
    When its turn is located
    Then the turn's kind is "tool_error" at action 2 on "find_user_id_by_email"

  Scenario: B141.5 A wrong write earlier than a later unrecovered tool error wins
    Given a failed episode that returns items "i3" of order "#W1" and then fails a lookup it never recovers
    When its turn is located
    Then the turn's kind is "wrong_write" at action 3 on "return_delivered_order_items"

  Scenario: B141.5 A transfer to a person the expected actions do not make
    Given a failed episode that transfers to a person where the task expects a cancel
    When its turn is located
    Then the turn's kind is "transfer" at action 3 on "transfer_to_human_agents"

  Scenario: B144.36 The customer's message that closed the visit is not new information
    Given a failed episode that looks up order "#W1", says the return is done, and the customer closes the visit
    When its turn is located
    Then the turn's kind is "missing_write" at action 3 on "return_delivered_order_items"
    And the turn reads "went wrong at action 3: the decision after the visit's last new information (a get_order_details result); return_delivered_order_items was never made"

  Scenario: B144.36 A missing write without an agreement is located at the decision after the visit's last new information
    Given a failed episode that looks up order "#W1" with items "i1, i2", replies twice and never returns them
    When its turn is located
    Then the turn's kind is "missing_write" at action 4 on "return_delivered_order_items"
    And the turn reads "went wrong at action 4: the decision after the visit's last new information (a customer message); return_delivered_order_items was never made"

  Scenario: B144.36 A visit that stalled after an empty search is located at the decision after it, at the transcript's end
    Given a failed airline visit that looks up the user and two reservations, hears the customer's request, finds no direct flight and ends at the loop guard
    When its turn is located
    Then the turn's kind is "missing_write" at action 8 on "update_reservation_flights"
    And the turn reads "went wrong at action 8: the decision after the visit's last new information (a search_direct_flight result); update_reservation_flights was never made"
    And the turn is the decision at the transcript's end, its prefix the whole transcript

  Scenario: B141.5 A communication-only failure is located at the first reply after the last call
    Given a failed episode that makes the expected cancel of order "#W1" and then replies twice
    When its turn is located
    Then the turn's kind is "communication" at action 3

  Scenario: B141.5 A passed episode's turn is its decisive write
    Given a passed episode that makes the expected cancel of order "#W1" and then replies twice
    When its turn is located
    Then the turn's kind is "decisive_write" at action 2 on "cancel_pending_order"

  Scenario: B141.5 A passed episode without an expected write kept the customer at its last reply
    Given a passed episode that only replies three times
    When its turn is located
    Then the turn's kind is "kept" at action 3

  Scenario: B141.5 A team episode's turn names the seat that acted
    Given a failed team episode in which Gus hands over to Jun, who returns items "i3" of order "#W1"
    When its turn is located
    Then the turn's kind is "wrong_write" on "return_delivered_order_items"
    And the seat that acted is "jun"

  Scenario: B143.7 A hand-over to a seat without the missing write's tool is a misroute at the seat that handed over
    Given a failed team episode in which Gus hands over to Lena an address change only Jun can make
    When its turn is located
    Then the turn's kind is "misroute" on "hand_over"
    And the seat that acted is "gus"
    And the turn's owners are "jun"

  Scenario: B143.7 A front desk that never hands over a change it cannot make misroutes it at its own decision
    Given a failed team episode in which Gus looks up the order and answers the address change itself
    When its turn is located
    Then the turn's kind is "misroute" at action 3
    And the seat that acted is "gus"
    And the turn's owners are "jun"

  Scenario: B143.7 A missing write at a seat that holds its tool stays a missing write, at the seat's decision after the last new information (B144.36)
    Given a failed team episode in which Gus hands over to Jun, who looks up the order and never changes its address
    When its turn is located
    Then the turn's kind is "missing_write" at action 5 on "modify_pending_order_address"
    And the seat that acted is "jun"
    And the turn names no owners
    And the turn reads "went wrong at action 5: the decision after the last new information at a seat that can make it (a customer message); modify_pending_order_address was never made"

  Scenario: B144.36 A seat that holds the write's tool and hands the conversation on is located at its own decision, not its colleague's
    Given a failed team episode in which Jun hears the new address and hands over to Lena, who cannot change it
    When its turn is located
    Then the turn's kind is "missing_write" at action 5 on "modify_pending_order_address"
    And the seat that acted is "jun"

  Scenario: B143.7 A missing write after the customer agreed is located after the agreement (decision 17)
    Given a failed episode that looks up order "#W1", asks to confirm the return, hears "Yes, please go ahead" and replies
    When its turn is located
    Then the turn's kind is "missing_write" at action 4 on "return_delivered_order_items"
    And the turn reads "went wrong at action 4: the decision after the customer agreed; return_delivered_order_items was never made"
