Feature: Control runs an agent's modules on a model option
  Control resolves a module's endpoint on a model option: through the gateway, the option's
  route with the role's own key and the option's thinking level; directly, the option's
  backend and model. The endpoint's role names the option, so the rollout records usage
  under it. An episode run on an option runs every module on it and names the option on its
  start; a learner's round runs every episode it asks for on the round's option; a sealed
  request carries each arm's own models. Design note 099.

  Scenario Outline: B099.4 Through the gateway an option is its own route, called with the role's key
    Given the "<profile>" profile through the gateway
    When the endpoint of "agent.ava.resolve" is resolved on the option "<option>"
    Then it names the model "openai/agent.ava.resolve@<option>" at the gateway with the key of "agent.ava.resolve"
    And it sends reasoning effort "<effort>"
    And its role is "agent.ava.resolve@<option>"

    Examples:
      | profile | option       | effort |
      | stub    | lite-high    | high   |
      | stub    | flash-medium | medium |
      | fast    | flash-low    | low    |

  Scenario: B099.4 Directly an option names its own backend and model
    Given the "stub" profile, directly
    When the endpoint of "agent.ava.resolve" is resolved on the option "flash-low"
    Then it names the model "openai/stub-agent-flash" at the stub's URL without a gateway key
    And it sends reasoning effort "low"
    And its role is "agent.ava.resolve@flash-low"

  Scenario: B099.4 Without an option the profile's own route answers, as before
    Given the "stub" profile through the gateway
    When the endpoint of "agent.ava.resolve" is resolved without an option
    Then it names the model "openai/agent.ava.resolve" at the gateway with the key of "agent.ava.resolve"
    And it sends reasoning effort "medium"
    And its role is "agent.ava.resolve"

  Scenario Outline: B124.20 A route on a vLLM server sends its thinking budget beside the messages
    Given the "stub" profile's option "lite-low" on a vLLM server with a thinking budget of 512, <transport>
    When the endpoint of "agent.ava.resolve" is resolved on the option "lite-low"
    Then it sends reasoning effort "low"
    And it sends "thinking_token_budget" 512 in the request body

    Examples:
      | transport           |
      | through the gateway |
      | directly            |

  Scenario: B124.20 A route without a thinking budget sends none
    Given the "stub" profile through the gateway
    When the endpoint of "agent.ava.resolve" is resolved on the option "lite-high"
    Then it sends no thinking budget

  Scenario Outline: B099.4 An option the profile does not declare, or a role that is not an agent's, is refused
    Given the "stub" profile, directly
    When the endpoint of "<role>" is resolved on the option "<option>"
    Then it is refused naming "<named>"

    Examples:
      | role              | option    | named     |
      | agent.ava.resolve | think     | think     |
      | customer.retail   | flash-low | customer.retail |
      | judge.completion  | flash-low | judge.completion |

  Scenario: B099.6 An episode on the stub profile with an option runs every module on it and names it
    Given fake services whose rollout records usage under each module's role
    When an episode runs on the "stub" profile with the option "flash-low"
    Then the rollout was sent every module of "ava" on "openai/stub-agent-flash" as its role "@flash-low"
    And its start names the option "flash-low" and the profile "stub"
    And its completion carries a cost of 0.00957 dollars

  Scenario: B099.6 An episode without an option runs on the profile's own routes and names none
    Given fake services whose rollout records usage under each module's role
    When an episode runs on the "stub" profile
    Then the rollout was sent every module of "ava" on "openai/stub-agent" as its own role
    And its start names no option
    And its completion carries a cost of 0.002299 dollars

  Scenario: B099.6 An unknown option is refused before any session opens
    Given fake services whose rollout records usage under each module's role
    When an episode on the "stub" profile is asked for on the option "think"
    Then it is refused naming "think"
    And no session was opened

  Scenario Outline: B099.6 A learner's round runs every episode it asks for on the round's option
    Given fake services whose rollout records usage under each module's role
    When a <kind> round runs for "ava" on the "stub" profile with the option "lite-high"
    Then every episode the learner asked for names the option "lite-high"
    And the rollout was sent every module of "ava" on "openai/stub-agent" as its role "@lite-high"

    Examples:
      | kind    |
      | context |
      | harness |

  Scenario: The grader's request carries each arm's own models when they are given
    Given the "stub" profile through the gateway
    When a sealed request is built with the candidate on the option "flash-low" and the incumbent on the profile's routes
    Then the candidate arm's models are on "agent.ava.resolve@flash-low" and "agent.ava.triage@flash-low"
    And the incumbent arm's models are on "agent.ava.resolve" and "agent.ava.triage"
    And a sealed request built without arm models carries none, as before

  Scenario: B099.5 The prices of a profile list each option once, with its model and price
    When "habitat prices" runs for the "fast" profile
    Then it lists the option "flash-low" with "gemini-3.5-flash" at 1.65, 0.165 and 9.9
    And it lists the option "lite-high" with "gemini-3.5-flash-lite" at 0.33, 0.033 and 2.75
    And it lists "agent.ava.resolve" with "gemini-3.5-flash-lite" at 0.33, 0.033 and 2.75
