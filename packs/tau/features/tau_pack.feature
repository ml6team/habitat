@tau
Feature: The τ pack behaves like τ, behind Habitat's protocols
  Four τ-bench domains as environments, customers and evaluation suites. Steps go
  through τ's live path; state is a value; the grader's checks come from τ's own
  evaluators. Design note 012.

  Scenario: B012.3 An unknown tool is an error and changes nothing
    Given a fresh retail state
    When the agent calls the tool "launch_rocket"
    Then the result is an error
    And the state's digest is unchanged

  Scenario: B012.4 A customer-side tool called by the agent is an error and changes nothing
    Given a fresh telecom state
    When the agent calls the customer's tool "toggle_airplane_mode"
    Then the result is an error
    And the state's digest is unchanged

  Scenario: B012.5 A banking retrieval variant that needs the network is refused
    When a banking environment is built with retrieval "openai_embeddings"
    Then it is refused naming "openai_embeddings"

  Scenario: B012.6 Stepping is a function of state and call
    Given a fresh airline state
    When the first gold call is stepped twice on that state
    Then both results and digests are equal
    And the older state can still be stepped

  Scenario Outline: B012.7 Snapshot and restore keep the digest
    Given a fresh <domain> state after its gold calls
    When it is snapshot and restored
    Then the digest is unchanged

    Examples:
      | domain            |
      | retail            |
      | telecom           |
      | airline           |
      | banking_knowledge |

  Scenario Outline: B012.8 Every gold trajectory verifies through the pack
    When every <domain> task's gold calls are stepped from reset
    Then each final digest equals τ's own live replay
    And every pack check on the task's basis passes, except COMMUNICATE

    Examples:
      | domain            |
      | retail            |
      | telecom           |
      | airline           |
      | banking_knowledge |

  Scenario: B012.9 The catalogue carries τ's native splits
    Then the catalogues have 114, 114, 50 and 97 tasks
    And the native splits are 74/40, 74/40, 30/20 and none for banking

  Scenario: B012.10 Banking customers get exactly the tools their task allows
    Given a banking task whose customer may use a subset of the customer tools
    When its tools are listed
    Then its customer-side tools are exactly those the task allows

  # Amended by B130.1: a stop ends the conversation only after the agent has answered.
  Scenario: B012.11 A simulated customer who says stop ends the conversation
    Given a retail customer whose model replies "Thanks, that is all. ###STOP###"
    When the customer responds after the agent has answered once
    Then the reply ends the conversation with reason "stop"

  Scenario: B130.1 A stop in the customer's first message is not an ending
    Given a retail customer whose model replies "I would like to change my order. ###STOP###"
    When the customer responds to the agent's greeting
    Then the reply does not end the conversation
    And the reply's message is "I would like to change my order."

  # Amended by B132.2: a transfer the customer writes is only a stop, so the first message's
  # is not an ending either.
  Scenario: B130.2 An out-of-scope marker in the first message still ends it
    Given a retail customer whose model replies "I cannot go on. ###OUT-OF-SCOPE###"
    When the customer responds to the agent's greeting
    Then the reply ends the conversation with reason "out_of_scope"

  Scenario Outline: B132.1 A marker in a message that asks or agrees is removed once; the next one ends
    Given a retail customer whose model replies "<text>"
    When the customer responds after the agent has answered once
    Then the reply does not end the conversation
    And the reply's message is "<plain>"
    And the reply is marked deferred
    When the customer responds again
    Then the reply ends the conversation with reason "stop"

    Examples:
      | text                                                            | plain                                                |
      | Yes, please go ahead and make both those changes. ###STOP###     | Yes, please go ahead and make both those changes.     |
      | Can you also tell me the total? ###STOP###                       | Can you also tell me the total?                       |

  Scenario: B132.2 A transfer the customer writes never ends the conversation as a transfer
    Given a retail customer whose model replies "I want to talk to a human. Please transfer me now, this is taking too long. ###TRANSFER###"
    When the customer responds after the agent has answered once
    Then the reply does not end the conversation
    When the customer responds again
    Then the reply ends the conversation with reason "stop"

  Scenario Outline: B132.1 A short message that agrees or asks is not a closing
    Then the customer message "<text>" <closes> the conversation

    Examples:
      | text                                         | closes            |
      | Thanks, that's all ###STOP###                | closes            |
      | Great, have a nice day! ###STOP###           | closes            |
      | Yes, please go ahead ###STOP###              | does not close    |
      | OK, proceed with the exchange ###STOP###     | does not close    |
      | Can you confirm? ###STOP###                  | does not close    |

  Scenario: B132.3 A closing message ends the conversation at once
    Given a retail customer whose model replies "Thanks, that's all ###STOP###"
    When the customer responds after the agent has answered once
    Then the reply ends the conversation with reason "stop"

  Scenario: B132.9 The simulator is told it writes in the company's website chat
    Then the simulator's instructions say it is in the website's chat, before the scenario

  Scenario Outline: B130.3 Markers are read as the simulator writes them
    Then the customer message "<text>" reads as the ending "<reason>"

    Examples:
      | text                               | reason       |
      | All done, thanks. ###STOP###       | stop         |
      | All done, thanks. ###STOP          | stop         |
      | All done, thanks. ### stop ###     | stop         |
      | Nothing more I can say. ###OUT_OF_SCOPE | out_of_scope |
      | Nothing more I can say. ###OUT-OF-SCOPE | out_of_scope |
      | Transfer me. ###TRANSFER           | transfer     |
      | I will stop by the shop tomorrow.  | none         |

  # Amended by B132.9: the chat channel comes first.
  Scenario: B130.8 The simulator's instructions hold the scenario, then the stay clause
    Then the simulator's instructions for the scenario "Ask to cancel order 7." start with the channel and it, then hold the stay clause
    And a journey visit's simulator instructions keep the framing first and the notes last

  Scenario: B124.20 The customer's model call carries its route's thinking budget
    Given a retail customer whose endpoint carries a thinking budget of 512
    When the customer responds to the agent's greeting
    Then its model call asked for "thinking_token_budget" 512 in the request body
