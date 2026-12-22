Feature: The library's processes, labelled from gold calls
  The front desk's processes are renewals, holds, fee waivers, a handoff to a librarian and
  plain information. Design note 044.

  Scenario Outline: B044.7 Gold calls name a library process
    Given gold calls <calls>
    When the library pack labels them
    Then the label is "<label>"

    Examples:
      | calls                                     | label       |
      | "find_member", "get_loans", "renew_loan"  | renew_loan  |
      | "search_catalogue", "place_hold"          | place_hold  |
      | "find_member", "cancel_hold"              | cancel_hold |
      | "find_member", "waive_fee"                | waive_fee   |
      | "find_member", "transfer_to_librarian"    | transfer    |
      | "find_member", "get_loans"                | inform      |

  Scenario: B044.7 The library declares a sound catalogue and labels every task
    Given the library pack
    When its catalogue is checked and every task's gold is labelled
    Then the catalogue has no problem
    And every label is declared
