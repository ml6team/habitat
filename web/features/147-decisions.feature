Feature: Decisions: what waits for a person (design note 147 §6)
  The headline counts what waits, for the person's role. One amber card per open request, with
  its actions on a live control. Then what was decided before, and where a person is needed.

  Scenario: B147.1 a replay offers no action on a waiting request
    Given a replay with an open request
    When Decisions is shown
    Then the request is a card with its question
    And no action is offered and only GET requests are sent

  Scenario: B147.19 an open request is a card with its question and its actions
    Given open requests on a live control
    When Decisions is shown
    Then each is a card with its question and its actions
    And the headline's count equals the cards
    When a card is answered
    Then the answer goes to the map's endpoint with the token asked for once
    And the card is removed and a row is added to "Decided before"

  Scenario: B147.20 a plugin's approval and an alarm are listed and not answered
    Given a plugin's approval or an alarm among the open requests
    When Decisions is shown
    Then it is listed in the queue
    And it has no action

  Scenario: B147.21 where a person is needed
    Given a run's verification maps
    When Decisions is shown
    Then "Where a person is needed" has one row per kind of step
    And each row says who checked it at the baseline condition and who checks it now
    And a row whose check changed is marked
    Given no verification map
    Then the table is absent
