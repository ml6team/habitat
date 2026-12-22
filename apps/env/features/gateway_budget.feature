Feature: A spent gateway budget ends the customer's session with its own reason
  When the customer simulator's model call meets a key past its budget, the session ends as
  `counterpart_budget`, never as `counterpart_unavailable`, so control neither retries the
  episode as transient nor grades it. The customer's model is a stand-in. Design note 103.

  Scenario: B103.5 A customer that meets a spent budget ends the session as counterpart_budget
    Given a session whose customer's model the gateway answers 429 with the budget marker
    When the customer takes its turn
    Then the session ended as "counterpart_budget"
    And it did not end as "counterpart_unavailable"

  Scenario: B103.5 A customer that stays throttled still ends as counterpart_unavailable
    Given a session whose customer's model the gateway answers 429 without the budget marker on every attempt
    When the customer takes its turn
    Then the session ended as "counterpart_unavailable"
