Feature: Layer runs confirm their promotions, stop panels that cannot win, and measure a start once
  A layer run on the synthetic world, with confirmation and curtailment in its policy and
  P(better) of 0.9: every quality promotion is confirmed on fresh customers, a candidate's
  panel stops once neither route could adopt it, and a chained iteration's start reuses the
  panel its previous iteration played of it. Offline. Design note 137.

  Scenario: B137.1 No step is adopted on a confirmation that did not hold
    Given the layers spec "layers-retail" with confirmation and curtailment
    When it runs on the synthetic world
    Then no step whose confirmation did not hold is promoted or eligible

  Scenario: B137.1 A promotion the fresh customers do not confirm is recorded as no gain
    Given the layers spec "layers-retail" with confirmation and curtailment
    And fresh customers on which the incumbent wins every confirmation pair
    When it runs on the synthetic world
    Then some step the panel promoted on quality was not confirmed and recorded as "no_gain"
    And no step whose confirmation did not hold is promoted or eligible

  Scenario: B137.6 Every quality promotion carries its confirmation on fresh customers
    Given the layers spec "layers-retail" with confirmation and curtailment
    When it runs on the synthetic world
    Then every step promoted on quality, or eligible, carries a confirmation
    And each confirmation played the panel's discordant items at their seed plus the panel's repeats

  Scenario: B137.7 A candidate's panel stops once it can no longer be adopted
    Given the layers spec "layers-retail" with confirmation and curtailment
    When it runs on the synthetic world
    Then some candidate's panel stopped before the panel's end
    And a stopped panel played the items its incumbent failed first
    And no stopped panel's step is promoted or eligible

  Scenario: B137.11 A chained iteration's start reuses its previous iteration's panel of it
    Given the layers spec "layers-retail" chained over seeds 0 and 1, with confirmation and curtailment
    When it runs on the synthetic world
    Then the second iteration's start reuses every panel item the first played on that configuration
