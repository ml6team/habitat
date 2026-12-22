Feature: What each agent can and cannot do, and what each seat of the Shop reads
  Every agent's prompt holds a "You can" and a "You cannot" list in words, generated from the
  tools it holds and its store's limits as τ's policy states them. A seat of the Shop's team
  reads its own processes' rules only, and each "cannot" names the colleague who can. Every
  seat may transfer to a person. Offline on τ's retail policy and tools as the pack holds
  them; the last scenarios on τ's data. Design note 143 (B143.3 to B143.6).

  Scenario: B143.3 No "can" names a process the seat holds no tool for
    Given the Shop's team of three on the retail tools
    When each seat's lists are generated
    Then Gus can cancel a pending order and cannot change an order or return items
    And Jun can change a pending order's items, address and payment and the account's address
    And Lena can return and exchange a delivered order's items
    And every process a seat's "You can" names is one whose tool the seat holds

  Scenario: B143.3 A seat's "cannot" names the colleague who can
    Given the Shop's team of three on the retail tools
    When each seat's lists are generated
    Then Gus's "You cannot" names Jun for changing an order and Lena for returns
    And Jun's "You cannot" names Gus for cancelling and Lena for returns
    And Lena's "You cannot" names Gus for cancelling and Jun for changing an order
    And every seat is told to hand over without collecting the change's details

  Scenario: B143.3 A single store's agent reads the lists after the preamble of its whole policy
    Given the retail policy and every retail tool
    When the policy for a store's single agent is built
    Then the section "What you can and cannot do" follows the preamble and comes before "Domain basic"
    And its "You can" names cancelling, changing, returning and exchanging orders and changing the account's address
    And its "You cannot" names no colleague
    And the policy still holds every section of τ's retail policy

  Scenario: B143.4 A seat's policy holds no rule about a process it does not own
    Given the retail policy and the Shop's team of three
    When Gus's policy is sliced
    Then it holds the section "Cancel pending order"
    And it holds none of "Modify pending order", "Return delivered order" and "Exchange delivered order"
    And its preamble lists none of the store's capabilities
    And it holds no rule on exchange or modify tools

  Scenario: B143.4 Jun's policy holds the account address's own section
    Given the retail policy and the Shop's team of three
    When Jun's policy is sliced
    Then it holds the section "Modify the account's default address"
    And it says the account's default address can be changed at any time
    And it says a pending order's address is changed on its own when the customer wants that too
    And its generic rule on pending or delivered orders says it does not limit the account's address
    And it holds none of "Cancel pending order", "Return delivered order" and "Exchange delivered order"

  Scenario: B143.6 Every seat holds the transfer to a person
    Given the Shop's team of three on the retail tools
    When each seat's tools are scoped
    Then every seat holds "transfer_to_human_agents"
    And only Jun holds "modify_user_address"
    And only Gus holds "cancel_pending_order"

  Scenario: B143.5 The customer's channel line says a colleague is not a transfer
    When a customer's instructions are written for a visit
    Then they say the company may pass the chat between colleagues and that this is not a transfer to a human

  @tau
  Scenario: B143.3 Every agent of the commerce demo has both lists on τ's data
    Given τ's data at the pinned tag
    When the prompt of each store's single agent and of each seat of the Shop is built
    Then each holds a "You can" and a "You cannot" list after its preamble
    And each "You can" names only processes whose tools the agent holds
