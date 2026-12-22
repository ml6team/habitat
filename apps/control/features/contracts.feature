Feature: Contract tests per role on the eu endpoint, through agentgateway
  One probe per behaviour, with the prompts and parameters Habitat really sends, through
  agentgateway to Google Cloud's eu endpoint, under a hard spend cap. What each model's
  documentation says is data (gateway/contracts.yaml). Offline scenarios check the rules on
  answers in the shape agentgateway v1.5.0 returns; @live scenarios run them for real and
  skip, saying what is missing, without the project, its credentials or Docker.
  Design note 087.

  Scenario: B087.1 Without the project, credentials or Docker every contract scenario skips
    Given no project id, no credentials file and no Docker
    When the contract run's prerequisites are checked
    Then it skips with one message naming "GOOGLE_CLOUD_PROJECT", "make fast-credentials" and "Docker"
    And no call is made

  Scenario: B087.1 A named running gateway needs its keys file, not Docker
    Given a project id, a credentials file, no Docker, and a running gateway named without its keys file
    When the contract run's prerequisites are checked
    Then it skips with one message naming "HABITAT_CONTRACT_KEYS" and not "Docker"

  @checkout
  Scenario: B087.2 A probe whose worst case passes the cap is not sent, nor any after it
    Given the fast probes of the reference workspace and a cap of 0.05 dollars
    When the run sends them to a gateway that answers every call
    Then fewer probes were sent than planned
    And the report says the run stopped at the cap before the first probe not sent
    And the recorded spend is at most 0.05 dollars

  @checkout
  Scenario: B087.3 A probe whose model has no price is not sent
    Given the fast probes with "person.desk_reviewer" routed to an unpriced model "partner-model-to-verify"
    When the run sends them to a gateway that answers every call
    Then "person.verdict" is not sent and fails naming "person.desk_reviewer" and "partner-model-to-verify"

  @checkout
  Scenario: B087.3 A probe whose model the documented contracts do not know is not sent
    Given the fast probes with "customer.*" routed to a priced model the contracts do not list
    When the run sends them to a gateway that answers every call
    Then "customer.reply" is not sent and fails naming "gateway/contracts.yaml"

  @checkout
  Scenario: B087.4 A setting the model rejects is caught before the call
    Given the fast probes with "person.*" routed to "claude-sonnet-5-5" at temperature 0
    When the run sends them to a gateway that answers every call
    Then "person.verdict" is not sent and fails naming "temperature"

  Scenario Outline: B087.5 An answer that breaks the usage contract fails its probe
    Given an answer to "judge.verdict" with <fault>
    When the answer is checked
    Then the probe fails naming "<named>"

    Examples:
      | fault                                   | named           |
      | no choices                              | chat completion |
      | no prompt tokens                        | prompt_tokens   |
      | more cached than prompt tokens          | cached          |
      | more reasoning than completion tokens   | reasoning       |
      | a total other than prompt plus completion | total_tokens  |
      | more completion tokens than max_tokens  | max_tokens      |

  Scenario Outline: B087.6 Control sends a Vertex route's thinking level
    Given the fast profile routes "agent.*" with reasoning effort "<effort>"
    When control builds the endpoint of "agent.ava.resolve" through the gateway
    Then it sends reasoning effort "<sent>"

    Examples:
      | effort | sent    |
      | none   | minimal |
      | low    | low     |
      | medium | medium  |
      | high   | high    |

  Scenario: B087.6 Other backends send their reasoning effort unchanged
    Given the local_fast profile
    When control builds the endpoint of "agent.ava.resolve" through the gateway
    Then it sends reasoning effort "none"

  Scenario: B087.7 The credentials go into the gateway's container only
    When the standalone gateway's commands are built with a credentials file
    Then only the gateway's container receives the credentials, read-only and owned by its user
    And only the gateway's container sets "GOOGLE_APPLICATION_CREDENTIALS"
    And every published port binds 127.0.0.1

  @checkout
  Scenario: B087.8 The agent's resolve answer calls a listed tool
    Given the agent's answer "calls find_user_id_by_name_zip with object arguments"
    When the answer to "agent.tool_call" is checked
    Then the probe passes
    Given the agent's answer "calls an unlisted tool"
    When the answer to "agent.tool_call" is checked
    Then the probe fails naming "not listed"
    Given the agent's answer "replies without calling a tool"
    When the answer to "agent.tool_call" is checked
    Then the probe fails naming "no tool call"

  @checkout
  Scenario: B087.9 Native tool calls survive the round trip
    Given the customer's answer calls the offered tool with JSON arguments under an id with a thought signature
    When the answer to "customer.tools" is checked
    Then the probe passes
    And the follow-up sends the tool's result under the same id
    Given the follow-up is answered with text
    When the answer to "customer.tool_result" is checked
    Then the probe passes

  @checkout
  Scenario: B087.10 The customer at temperature 0 says the same thing three times
    Given three customer answers "Hi, I need to change my order." , "Hi, I need to change my order." and "Hi, I need to change my order."
    When the customer's answers are compared
    Then the probe passes
    Given three customer answers "Hi, I need to change my order." , "Hello! I want to change an order." and "Hi, I need to change my order."
    When the customer's answers are compared
    Then the probe fails naming "differ"

  @checkout
  Scenario: B087.11 Reflection thinks at its default level
    Given a reflection answer with text and 640 reasoning tokens
    When the answer to "reflect.text" is checked
    Then the probe passes
    Given a reflection answer with text and no reasoning tokens
    When the answer to "reflect.text" is checked
    Then the probe fails naming "thinking"

  @checkout
  Scenario: B087.12 Judges answer with a score, and structured output parses
    Given a judge answer '{"score": 0.8, "feedback": "Verified and cancelled."}'
    When the answer to "judge.verdict" is checked
    Then the probe passes
    Given a judge answer 'The agent did well.'
    When the answer to "judge.verdict" is checked
    Then the probe fails naming "no JSON object"
    Given a structured judge answer '{"score": 1, "feedback": "Done."}'
    When the answer to "judge.structured" is checked
    Then the probe passes

  @checkout
  Scenario: B087.13 The simulated person answers with a verdict the subject allows
    Given a person answer '{"verdict": "ok", "note": "Identity verified before the cancellation."}'
    When the answer to "person.verdict" is checked
    Then the probe passes
    Given a person answer '{"verdict": "approve", "note": "Fine."}'
    When the answer to "person.verdict" is checked
    Then the probe fails naming "not a verdict"

  @checkout
  Scenario: B087.14 Thinking levels reach the model
    Given thinking answers with reasoning tokens: default 410, none 0, low 120, medium 380, high 1200
    When the thinking probes are compared
    Then the probe passes
    Given thinking answers with reasoning tokens: default 0, none 0, low 0, medium 0, high 0
    When the thinking probes are compared
    Then the probe fails naming "high"

  @checkout
  Scenario: B087.15 A repeated static prefix is served from cache
    Given cache answers with cached input tokens 0, 0, 4096 and 4096 of 5300 each
    When the cache probes are compared
    Then the probe passes
    Given cache answers with cached input tokens 0, 0, 0 and 0 of 5300 each
    When the cache probes are compared
    Then the probe fails naming "cached"

  @checkout
  Scenario: B087.16 Every call is recorded with its cost
    Given the fast probes of the reference workspace and a cap of 1.00 dollars
    When the run sends them to a gateway that answers every call
    Then every call is recorded as a call record with its role, model, status, latency and usage
    And the run's spend is the sum of the calls' costs at the price table

  @live
  Scenario: B087.8 Live: the agent calls a listed tool through the gateway
    Given the contract run against the eu endpoint through agentgateway
    Then the probes "agent.tool_call" pass

  @live
  Scenario: B087.9 Live: native tool calls survive the round trip
    Given the contract run against the eu endpoint through agentgateway
    Then the probes "customer.tools, customer.tool_result" pass

  @live
  Scenario: B087.10 Live: the customer simulator at temperature 0
    Given the contract run against the eu endpoint through agentgateway
    Then the probes "customer.reply, customer.repeat" pass

  @live
  Scenario: B087.11 Live: reflection
    Given the contract run against the eu endpoint through agentgateway
    Then the probes "reflect.text" pass

  @live
  Scenario: B087.12 Live: judges
    Given the contract run against the eu endpoint through agentgateway
    Then the probes "judge.verdict, judge.repeat, judge.structured" pass

  @live
  Scenario: B087.13 Live: the simulated person
    Given the contract run against the eu endpoint through agentgateway
    Then the probes "person.verdict" pass

  @live
  Scenario: B087.14 Live: thinking levels and temperature
    Given the contract run against the eu endpoint through agentgateway
    Then the probes "thinking.default, thinking.none, thinking.low, thinking.medium, thinking.high, agent.temperature" pass

  @live
  Scenario: B087.15 Live: implicit caching
    Given the contract run against the eu endpoint through agentgateway
    Then the probes "cache.first, cache.repeat" pass

  @live
  Scenario: B087.16 Live: every call recorded, within the cap
    Given the contract run against the eu endpoint through agentgateway
    Then every call is recorded as a call record with its role, model, status, latency and usage
    And the run's spend is at most its cap
