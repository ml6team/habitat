Feature: Token cost comes from a price table, and only Fast episodes reach the post
  A workspace's price table holds US dollars per million tokens per model and token kind,
  with its retrieval date and source. A role's price is its route's model's, through the
  profile; an episode's cost is the agent's tokens times those prices, and none when a
  role has no price. Design note 071.

  Background:
    Given the reference workspace with its price table

  Scenario: B071.1 A role without a price gives no cost, never zero
    When the cost of an episode on the "local" profile is computed
    Then the cost is none

  Scenario: B071.1 One unpriced role makes the whole episode's cost none
    Given the stub profile routes the agent's triage to a model with no price
    When the cost of an episode on the "stub" profile is computed
    Then the cost is none

  Scenario Outline: B071.2 A price table that is not plain prices is refused
    Given a price table with <flaw>
    When the workspace is loaded
    Then it is refused naming "<field>"

    Examples:
      | flaw                                        | field              |
      | a credential-shaped value in its source     | source             |
      | a negative input price                      | input              |
      | a stand-in priced as a model it does not price | priced_as       |

  Scenario: B071.3 The cost separates input, cached input and output
    Given an episode whose resolve role used 10000 input tokens, 8000 of them cached, and 500 output tokens
    When the cost of an episode on the "fast" profile is computed
    Then the cost is 0.002299 dollars

  Scenario: B071.3 The stub is priced as the model it stands in for
    Given an episode whose resolve role used 10000 input tokens, 8000 of them cached, and 500 output tokens
    When the cost of an episode on the "stub" profile is computed
    Then the cost is 0.002299 dollars

  Scenario: B071.10 Every role has a price or says it has none
    When the prices of the "fast" profile are listed per role
    Then "agent.ava.resolve" is priced at 0.33, 0.033 and 2.75 per million tokens
    And "customer.retail" is priced at 0.275, 0.0275 and 1.65 per million tokens
    And "person.desk_reviewer" has no price

  Scenario Outline: B071.9 Only Fast episodes may reach the post
    Then the profile "<profile>" is <verdict> for the post

    Examples:
      | profile    | verdict      |
      | fast       | publishable  |
      | stub       | not publishable |
      | local      | not publishable |
      | local_fast | not publishable |
      | test       | not publishable |

  Scenario: B071.8 Spend per role adds up the episodes' usage
    Given two episodes whose resolve role used 1000 input tokens and 100 output tokens each
    When the spend on the "fast" profile is folded
    Then "agent.ava.resolve" made 2 calls with 2000 input and 200 output tokens
    And the total is 0.00121 dollars

  # Design note 093: the customer simulator's and the simulated person's tokens.

  Scenario: B093.1 A record and an attempt written before note 093 load unchanged
    Given an episode record and an attempt line written before note 093
    When they are loaded
    Then the record has no customer usage and its archive keeps its digest
    And the attempt names no role and no profile

  Scenario: B093.2 A customer's or a person's role without a price is listed, never zero
    Given two episodes whose resolve role used 1000 input tokens and 100 output tokens each
    And each episode's customer on "customer.retail" used 400 input tokens and 40 output tokens
    And a simulated person's call on "person.desk_reviewer" that used 900 input tokens and 30 output tokens
    When the spend on the "fast" profile is folded with the simulated person's calls
    Then "customer.retail" made 2 calls with 800 input and 80 output tokens
    And "person.desk_reviewer" made 1 calls with 900 input and 30 output tokens
    And "person.desk_reviewer" is among the roles without a price
    And the total spend is 0.001562 dollars over 2 episodes and 1 simulated-person call

  Scenario: B093.3 An attempt recorded before roles were is kept under its answerer, without a price
    Given an attempt by "person.desk_reviewer" that names no role and used 500 input tokens and 20 output tokens
    When the simulated person's usage is taken from the attempts
    Then it is 1 call on "person.desk_reviewer" with 500 input and 20 output tokens
    When the spend on the "stub" profile is folded with that usage
    Then "person.desk_reviewer" is among the roles without a price
    And the total spend is 0 dollars over 0 episodes and 1 simulated-person call

  Scenario: B093.4 Attempts count their tokens whatever their outcome, and nothing without usage
    Given a scripted attempt without usage, an unparsed attempt with usage and an answered attempt with usage, on "person.desk_reviewer"
    When the simulated person's usage is taken from the attempts
    Then it is 2 calls on "person.desk_reviewer"
