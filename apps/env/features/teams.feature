Feature: A company's team in one conversation
  A team session seats the front desk first; `hand_over` moves the seat to a colleague, who
  sees the conversation, the note and whether the customer is verified. Each role holds only
  its own tools. Offline, on the memory pack. Design note 133.

  Scenario: B133.1 A role's call outside its tools is refused and changes nothing
    Given a team session on "t4" with Gus at the front desk and Jun on cancellations
    When Gus calls "cancel" on order "o1"
    Then the call is refused as a tool the session does not offer
    And order "o1" is still pending

  Scenario: B133.3 A handover to a colleague the team does not have is refused
    Given a team session on "t4" with Gus at the front desk and Jun on cancellations
    When Gus hands over to "ava" with the note "please cancel"
    Then the handover is refused and Gus keeps the seat

  Scenario: B133.5 The colleague takes the seat with the note and the customer's verification
    Given a team session on "t4" with Gus at the front desk and Jun on cancellations
    When Gus calls "look" on order "o1"
    And Gus hands over to "jun" with the note "cancel o1"
    Then Jun holds the seat with the tools "look, cancel, hand_over"
    And the seat's conversation ends with a handover note naming "cancel o1"
    When Jun calls "cancel" on order "o1"
    Then order "o1" is cancelled
    And the record's calls name "gus" then "jun", and its seats are "gus, jun"
    And the call log holds no handover

  Scenario: B133.4 A fifth handover ends the episode as a loop
    Given a team session on "t4" with Gus at the front desk and Jun on cancellations
    When the seat is handed over five times between Gus and Jun with notes
    Then the session has ended with "handover_loop"

  Scenario: B133.4 A hand-back without a note is refused
    Given a team session on "t4" with Gus at the front desk and Jun on cancellations
    When Gus hands over to "jun" with the note "cancel o1"
    And Jun hands back to "gus" with no note
    Then the handover is refused and Jun keeps the seat

  Scenario: B143.5 The hand-over tells the agent to go on as one company, not to announce a transfer
    Given a team session on "t4" with Gus at the front desk and Jun on cancellations
    Then the hand-over's description says not to say it is transferring and not to collect the change's details
    And Gus's team section names Jun and what Jun does in words

  Scenario: B143.6 A seat's triage offers its own processes, the transfer and the hand-over only
    Given a team session on "t4" with Gus at the front desk and Jun on cancellations
    Then Gus's seat offers triage "inform, transfer, hand_over"
    When Gus hands over to "jun" with the note "cancel o1"
    Then Jun's seat offers triage "cancel_order, transfer, hand_over"

  Scenario: B143.2 A team whose roles leave only the transfer unlisted opens
    Given a team session on "t4" with Gus at the front desk and Jun on cancellations
    Then the session is the team's, though no role lists "transfer"

  Scenario: B143.7 The record names each seat's tools
    Given a team session on "t4" with Gus at the front desk and Jun on cancellations
    When Gus calls "look" on order "o1"
    Then the record's seat tools are "gus: look, hand_over" and "jun: look, cancel, hand_over"

  Scenario: B143.6 A seat's view is served without a session
    When the seat of "jun" on task "t4" is asked for
    Then it answers Jun's policy, the tools "look, cancel, hand_over" and the triage "cancel_order, transfer, hand_over"
    And a seat for an agent the team does not have is not found
