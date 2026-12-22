Feature: The stub replays the hosted models' recorded shape
  A recorder folds recorded model calls, from a contract run's call records or the
  gateway's trace store, into a calibration file: per role, paired samples of latency,
  output and thinking tokens, and the role's characters per token. The stub replays it per
  model, pooling the roles the stub profile routes there. Sealed calls are never read.
  Design note 088.

  Scenario: B088.1 A sealed span is never read
    Given a trace store line holding a sealed model call's span for "agent.ava.resolve"
    When the trace store is read
    Then it gives no call record
    And 1 span is counted as sealed

  Scenario: B088.2 Unreadable lines and impossible counts are skipped and counted
    Given call records with a line that is not JSON, a negative output count, more cached than input tokens and more reasoning than output tokens
    And one good record for "customer.retail"
    When the call records are read
    Then 1 record is read and 4 lines are counted as unreadable

  Scenario: B088.3 A role without a successful call has no samples, and its stub model keeps its timing
    Given 3 throttled calls for "person.reviewer"
    When the records are calibrated
    Then "person.reviewer" has 0 samples, 0 calls and 3 throttled
    When the calibration is applied to the default script
    Then "stub-person" keeps its timing and has no samples

  Scenario: B088.4 Throttled and failed calls are counted, never sampled
    Given 4 successful calls, 2 throttled calls and 1 call answered 400 for "agent.ava.resolve"
    When the records are calibrated
    Then "agent.ava.resolve" has 4 samples, 4 calls, 2 throttled and 1 failed

  Scenario: B088.5 Only model calls' server spans are read
    Given the recorded trace store fixture
    When the trace store is read
    Then it gives 3 call records, for "agent.ava.resolve", "agent.ava.triage" and "customer.retail"
    And the record for "agent.ava.resolve" has 1.84 seconds, 5300 input tokens, 4096 cached, 412 output and 230 reasoning
    And no record comes from an outbound span or a tool span

  Scenario: B088.6 A role keeps at most the limit, with the extremes
    Given 2000 successful calls for "agent.ava.resolve" with latencies from 0.5 to 9.5 seconds
    When the records are calibrated with a limit of 64
    Then "agent.ava.resolve" has 64 samples and 2000 calls
    And its samples include the shortest and the longest latency

  Scenario: B088.7 Characters per token and the summary come from the recorded calls
    Given successful calls for "judge.completion" of 1.0, 2.0, 3.0 and 4.0 seconds with 4000 prompt characters and 1000 input tokens each
    When the records are calibrated
    Then "judge.completion" has 4.0 characters per token
    And its summary's median latency is 2.0 seconds and its mean 2.5

  Scenario: B088.8 Each stub model pools its roles in proportion to their calls
    Given 30 successful calls for "agent.ava.resolve" and 10 for "agent.ava.triage", and 5 for "reflect.gepa"
    When the records are calibrated
    And the calibration is applied to the default script with a limit of 8
    Then "stub-agent" has 6 samples from "agent.ava.resolve" and 2 from "agent.ava.triage"
    And "stub-text" has 5 samples
    And "stub-customer" has no samples

  Scenario: B088.9 A calibrated persona answers with a recorded sample
    Given a calibration where every "agent.*" call took 7 milliseconds with 300 output tokens, 200 of them reasoning, at 2.0 characters per token
    When it is applied and a resolve request of 2000 characters is posted for model "stub-agent"
    Then the call waited 7 milliseconds
    And the usage reports 300 output tokens with 200 reasoning and 1000 input tokens

  Scenario: B088.9 The same request in the same arrival draws the same sample
    Given a calibration with 20 different "agent.*" calls
    When 12 different resolve requests are answered by two fresh stubs with the same seed
    Then each request got the same latency and the same output tokens from both
    And every latency and output count is one of the recorded calls'

  Scenario: B088.10 The latency range applies only to uncalibrated personas
    Given a calibration for "customer.*" calls of 9 milliseconds only
    When the stub serves it with a latency range of 1 to 2 milliseconds
    Then a customer call waits 9 milliseconds
    And a text call waits between 1 and 2 milliseconds

  Scenario: B088.11 From recorded fixtures to a calibration the stub serves
    Given the recorded call records and trace store fixtures
    When habitat-stub calibrate writes a calibration from both
    Then the file loads as a calibration with roles from both sources
    And it names "stub-person" as left uncalibrated
    And habitat-stub serve loads it
