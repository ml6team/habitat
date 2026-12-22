Feature: Model options name which hosted model and thinking level an agent's modules run on
  A profile may declare options in models.yaml: named routes an agent's modules may run on
  instead of the profile's own. The gateway serves each agent role's option as a route of
  its own, named after the role and the option, which only the role's own key may call;
  prices resolve the option's model; an episode records the option it ran on. Options apply
  to agent roles only: the customer simulator, the judges and reflection never change
  within an experiment. Design note 099.

  Background:
    Given the reference workspace with its options and its price table

  Scenario Outline: B099.1 An option that is not a well-formed route of a declared profile is refused
    Given a models file with <flaw>
    When the workspace is loaded
    Then it is refused naming the option "<option>"

    Examples:
      | flaw                                                              | option   |
      | the fast option "Lite_Low"                                        | Lite_Low |
      | the fast option "-low"                                            | -low     |
      | the fast option "flash-us" on the undeclared backend "vertex_us"  | flash-us |
      | the option "lite-low" for the undeclared profile "cloud"          | lite-low |

  Scenario: B099.2 Options render no credential, and only the agent role's own key calls them
    When the gateway configuration is rendered for every profile
    Then no rendered configuration contains a credential value
    And every option route is allowed to exactly one key, its agent role's own
    And there is one model key per declared role and no other

  Scenario: B099.3 The Fast profile serves one route per agent role and option
    When the gateway configuration is rendered for the fast profile
    Then every agent role has one route per option of the profile, named after the role and the option
    And "agent.ava.resolve@flash-low" runs "gemini-3.5-flash" with reasoning effort "low" as a default
    And "agent.ava.resolve@lite-high" runs "gemini-3.5-flash-lite" with reasoning effort "high" as a default
    And "agent.ava.triage@flash-medium" runs "gemini-3.5-flash" with reasoning effort "medium" as a default
    And no customer, judge, reflection, design or person role has an option route

  Scenario: B099.5 Usage under an option is priced at the option's model
    Given an episode whose "agent.ava.resolve@flash-low" usage was 10000 input tokens, 8000 of them cached, and 500 output tokens
    When the cost of the episode on the "fast" profile is computed
    Then the cost is 0.00957 dollars
    And that usage alone is priced at 0.00957 dollars

  Scenario: B099.5 The stub's stand-in for the larger model is priced as it
    Given an episode whose "agent.ava.resolve@flash-low" usage was 10000 input tokens, 8000 of them cached, and 500 output tokens
    When the cost of the episode on the "stub" profile is computed
    Then the cost is 0.00957 dollars

  Scenario Outline: B099.5 An option without a price gives no cost, never zero
    Given an episode whose "<role>" usage was 1000 input tokens, 0 of them cached, and 100 output tokens
    When the cost of the episode on the "<profile>" profile is computed
    Then the cost is none
    And that usage alone is priced at none

    Examples:
      | role                         | profile | why                                  |
      | agent.ava.resolve@think      | local   | the local model has no price         |
      | agent.ava.resolve@flash-low  | local   | the local profile has no such option |
      | customer.retail@flash-low    | fast    | options are for agent roles only     |

  Scenario: B099.5 The prices list every agent role's options
    When the prices of the "fast" profile are listed per role
    Then "agent.ava.resolve@flash-medium" runs "gemini-3.5-flash" priced at 1.65, 0.165 and 9.9 per million tokens
    And "agent.ava.resolve@lite-low" runs "gemini-3.5-flash-lite" priced at 0.33, 0.033 and 2.75 per million tokens
    And every declared role is listed, and beside them only each agent role's options

  Scenario: B099.6 An episode's start names the option it ran on
    When an episode start with the option "flash-low" is recorded and loaded again
    Then its start names the model option "flash-low"
    And its hash is unchanged

  Scenario: B099.6 Envelopes recorded before this note keep their hashes
    Given the sample run's log, recorded before this note
    When it is loaded again
    Then no episode start names a model option
    And every envelope's hash is unchanged

  Scenario: B099.7 Every profile of both workspaces, with its options, passes the gateway's schema
    When every profile of both workspaces is rendered
    Then each configuration validates against the pinned agentgateway schema
    And each holds a route for every agent role and option its profile declares
