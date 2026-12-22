Feature: Agents keep a memory stream and plan their day
  Memories are events: observations after every case, with importance from the verifier, and
  plans. Retrieval weighs recency, importance and relevance equally. Plans are validated
  against the agent's badges. Design note 033.

  Scenario: B033.1 A plan outside the agent's badges is refused
    Given an agent with the retail and airline badges at 10:00
    When a plan naming telecom is validated
    Then it is refused because telecom is not one of its badges
    And the rule plan is used and recorded as not valid

  Scenario Outline: B033.1 A malformed plan is refused
    Given an agent with the retail and airline badges at 10:00
    When a plan with <problem> is validated
    Then it is refused because of <reason>

    Examples:
      | problem              | reason                 |
      | times out of order   | times out of order     |
      | seven blocks         | too many blocks        |
      | a block before now   | times out of order     |

  Scenario: B033.2 Planning is event-driven and bounded
    Given a self-organised floor where no trigger fires after the day's start
    When a day runs
    Then each agent is asked for exactly one plan
    Given a self-organised floor whose queues shift every few minutes
    When a day runs
    Then no agent is asked for more than three re-plans
    And no two of an agent's plans are less than 30 minutes apart

  Scenario Outline: B033.3 Importance is the verifier's surprise
    Given an agent whose expected pass rate in retail is 0.8
    When a case <outcome> and the agent <handed> handed off
    Then the observation's importance is <importance>

    Examples:
      | outcome | handed  | importance |
      | fails   | has not | 8          |
      | passes  | has not | 3          |
      | fails   | has     | 10         |

  Scenario: B033.4 Retrieval weighs recency, importance and relevance
    Given two memories equal but for their age
    Then the newer is retrieved first
    Given two memories equal but for their importance
    Then the more important is retrieved first
    Given a memory about retail and one about airline, equal otherwise
    When memories are retrieved for "retail queue"
    Then the retail memory is retrieved first

  Scenario: B033.5 Reflection becomes due, but no round starts
    Given an agent whose memories sum to an importance of 150
    When the floor is projected
    Then the agent is marked reflection due
    And no learning round is recorded

  Scenario: B033.7 Memories and plans come from the log alone
    Given a self-organised day's log
    When the memory streams are projected twice
    Then they are equal and every memory is a recorded event
