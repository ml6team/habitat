Feature: The stub answers with the hosted models' shape
  The stub serves the `fake` backend offline: scripted answers per persona, a latency per
  call, throttling at a set rate, and usage with input, cached input and output tokens.
  What it answers is data it loads; its draws are seeded. Design note 068.

  Background:
    Given the default script with latencies from 1 to 3 milliseconds and seed 7

  Scenario: B068.1 An unknown model is refused
    When a request for model "gemini-0" is posted
    Then the answer is 404 naming "gemini-0"
    And the ledger counts no call

  Scenario: B068.2 A throttle rate of one throttles every call
    Given a throttle rate of 1
    When a resolve request for model "stub-agent" is posted
    Then the answer is 429 with a rate-limit error and no usage
    And the ledger counts 1 throttled call for "stub-agent"

  Scenario: B068.3 Calls above the capacity are throttled
    Given a capacity of 2 calls in flight
    And 2 calls are in flight
    When a resolve request for model "stub-agent" is posted
    Then the answer is 429 with a rate-limit error and no usage

  Scenario: B068.4 The same seed throttles and times the same requests in any order
    Given a throttle rate of 0.5
    When 12 different requests are answered in one order and then in the reverse order
    Then each request got the same latency and the same throttle decision both times

  Scenario: B068.5 A short prompt is never cached
    When a resolve request of 2000 tokens is posted twice for model "stub-agent"
    Then the second answer reports no cached input tokens

  Scenario: B068.6 A long prompt seen before is cached by its shared prefix
    When a resolve request of 6000 tokens is posted for model "stub-agent"
    And the same request with a longer conversation is posted for model "stub-agent"
    Then the second answer reports cached input tokens equal to the shared prefix's whole blocks
    And the cached input tokens are at least 4096

  Scenario: B068.6 Another model's cache is its own
    When a resolve request of 6000 tokens is posted for model "stub-agent"
    And the same request is posted for model "stub-text"
    Then the second answer reports no cached input tokens

  Scenario: B068.7 Latencies come from the range
    When 20 resolve requests are answered
    Then every latency lies between 1 and 3 milliseconds

  Scenario: B068.7 Recorded latencies replace the range
    Given the agent persona has recorded latencies of 2 and 5 milliseconds
    When 20 resolve requests are answered
    Then every latency is 2 or 5 milliseconds

  Scenario: B068.8 Resolve follows the plan of steps
    When the agent persona answers DSPy's resolve prompt after 0 agent actions
    Then the answer calls the first tool the prompt lists and says nothing
    When the agent persona answers DSPy's resolve prompt after 1 agent actions
    Then the answer says the plan's first line and calls no tool
    When the agent persona answers DSPy's resolve prompt after 2 agent actions
    Then the answer calls the second tool the prompt lists and says nothing

  Scenario: B068.8 Other DSPy signatures get neutral values
    When the agent persona answers DSPy's verifier prompt
    Then the answer approves with a reason

  Scenario: B068.9 Triage names the first process
    When the agent persona answers Habitat's triage prompt listing "exchange" and "refund"
    Then the answer is "exchange"

  Scenario Outline: B068.10 The customer says its lines, then stops
    When the customer persona answers after speaking <turns> times
    Then it says <line>

    Examples:
      | turns | line                  |
      | 0     | its first line        |
      | 1     | its second line       |
      | 5     | "###STOP###"          |

  Scenario: B127.6 The customer answers a journey's handover request with its note
    When the customer persona is asked for its handover note after the conversation
    Then it says its handover note, not a line of the conversation
