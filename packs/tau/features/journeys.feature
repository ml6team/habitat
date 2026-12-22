Feature: Journeys over the one-customer set (design notes 111 and 127)
  The commerce environment's catalogue is a draw of journeys: the companies a customer's agent
  visits in turn, each visit a task of note 117's one-customer set. On a visit, the customer's
  seat holds the customer's agent: τ's simulator, framed as an agent and given the notes it
  wrote on earlier visits; after the conversation it writes the next note.

  Scenario: B111.11 A candidate whose gold writes fall outside the template is never drawn
    Given a retail candidate whose gold changes a pending order's payment method
    When the shopping trip's eligible steps are chosen
    Then the candidate is not eligible, naming the action
    And a retail candidate whose gold returns delivered items is eligible

  Scenario: B111.12 The draw pairs each shop task once, each airline task at most once, by seed
    Given 4 eligible shop tasks and 6 eligible airline tasks
    When the shopping trip is drawn twice with the same seed
    Then the two draws are equal, with 4 journeys
    And each shop task appears once and no airline task twice
    And a draw with another seed pairs them differently

  Scenario: B111.28 A bank's discoverable call is read as the tool it calls; bookkeeping is no errand
    When a discoverable call to file a card dispute, and a verification log, are read as actions
    Then the dispute is a consequential write of file_credit_card_transaction_dispute_4829 with its parsed arguments
    And the verification log is no consequential write

  Scenario: B111.29 Each scenario names the companies it visits and what each visit must do
    Then the cancelled trip visits airline, shop and bank, and needs a cancellation, a return and a dispute
    And travel abroad visits airline and telco and needs a flight change and an abroad telco task

  Scenario: B127.2 A visit's customer is the customer's agent, with the notes of earlier visits last
    When the customer's instructions are built for a first visit, a later visit and an ordinary episode
    Then a visit's instructions open with the agent's framing and hold τ's scenario
    And a later visit's instructions end with the earlier notes
    # Amended by B130.8: the stay clause follows the scenario.
    And an ordinary episode's instructions are τ's scenario and the stay clause

  Scenario: B127.3 The handover note is the simulator's next turn, without τ's stop marker
    Given a customer whose simulator answers the note request with a note and the stop marker
    When it writes its handover note after a conversation
    Then the note is the simulator's text without the marker
    And the request it answered came after the conversation, as the company's turn

  @tau
  Scenario: B111.16 The commerce environment serves the three scenarios on τ's data
    Given the commerce environment on the workspace's draw
    When its catalogue and journeys are read
    Then every journey's steps are its scenario's companies in order, each of the one-customer set

  @tau
  Scenario: B143.8 The workspace lays each scenario out once per layout, each visit fitting its scenario
    Given the commerce environment on the workspace's draw
    When its layouts are read
    Then each layout holds the three scenarios in order, each visit a one-customer task of its store
    And each visit names the processes its gold exercises, the Shop's cancelled-trip visit cancel_order and return_items

  @tau
  Scenario: B143.8 A layout whose visit does not fit its scenario is refused, naming it
    Given a layout whose cancelled trip's Shop visit is task 22, which returns nothing
    When the commerce environment is built
    Then it is refused naming the layout, the cancelled trip and retail task 22
