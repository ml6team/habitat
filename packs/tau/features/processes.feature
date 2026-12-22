Feature: τ's processes, labelled from gold calls
  Each τ domain declares its processes; a task's process is that of its first defining gold
  call (telecom: the most specific stage present). Design note 044.

  Scenario Outline: B044.5 Gold calls name a retail or airline process
    Given the τ domain "<domain>"
    And gold calls <calls>
    When the τ pack labels them
    Then the label is "<label>"

    Examples:
      | domain  | calls                                                                  | label              |
      | retail  | "get_order_details", "cancel_pending_order"                            | cancel_order       |
      | retail  | "calculate", "return_delivered_order_items", "exchange_delivered_order_items" | return_items |
      | retail  | "find_user_id_by_email", "get_order_details"                           | inform             |
      | retail  | "transfer_to_human_agents"                                             | transfer           |
      | retail  | "modify_pending_order_address", "modify_pending_order_items"           | modify_order_address |
      | airline | "get_reservation_details", "update_reservation_flights"                | change_flights     |
      | airline | "cancel_reservation", "book_reservation"                               | cancel_reservation |

  Scenario Outline: B044.5 Telecom takes the most specific stage, banking strips tool suffixes
    Given the τ domain "<domain>"
    And gold calls <calls>
    When the τ pack labels them
    Then the label is "<label>"

    Examples:
      | domain            | calls                                                                     | label            |
      | telecom           | "toggle_airplane_mode", "grant_app_permission"                            | fix_mms          |
      | telecom           | "toggle_airplane_mode", "toggle_roaming"                                  | fix_mobile_data  |
      | telecom           | "send_payment_request", "make_payment", "resume_line"                     | fix_no_service   |
      | telecom           | "get_customer_by_phone", "transfer_to_human_agents"                       | transfer         |
      | banking_knowledge | "log_verification", "call_discoverable_agent_tool:open_bank_account_4821" | bank_account     |
      | banking_knowledge | "log_verification", "apply_for_credit_card"                               | apply_for_credit_card |
      | banking_knowledge | "give_discoverable_user_tool:get_card_last_4_digits", "call_discoverable_agent_tool:file_credit_card_transaction_dispute_4829" | credit_card_dispute |
      | banking_knowledge | "log_verification", "get_user_information_by_id"                          | inform           |

  Scenario: B044.5 Every domain's catalogue is sound and every label it gives is declared
    Given each of the four τ domains
    When its catalogue is checked and random call sequences are labelled
    Then no catalogue has a problem
    And every label is one its domain declares

  @tau
  Scenario: B044.6 Every base task of the four domains has a declared process
    Given τ's data at the pinned tag
    When every base task's gold is labelled
    Then every label is declared by its domain
