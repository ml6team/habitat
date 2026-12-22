Feature: The grader grades governed episodes from the gateway's spans as well
  For an episode whose tools went through the gateway, the grader reads the gateway's tool
  spans from the trace store in its own zone and compares them with the runtime's log
  before it replays anything. A forged, hidden or altered call is a tamper alarm, not a
  verdict. Design notes 077 and 078.

  Background:
    Given a grader with a trace store
    And a governed episode on "shop" task "t1" in which the agent looked up and cancelled order "o1"

  Scenario: B077.1 A forged call in the runtime's log raises the tamper alarm
    Given the gateway's spans of the agent's calls are in the trace store
    And the runtime's log gains a cancellation the agent never made, chained and replayable
    When the episode is graded as governed
    Then the outcome is a tamper alarm naming that call: "no gateway span records it"

  Scenario: B077.2 A forwarded call the runtime's log leaves out raises the tamper alarm
    Given the gateway's spans of the agent's calls are in the trace store
    And a span of a lookup the gateway forwarded and the tools answered
    When the episode is graded as governed
    Then the outcome is a tamper alarm: "the runtime's log leaves out"

  Scenario: B077.3 A logged result the gateway never saw raises the tamper alarm
    Given the gateway's spans of the agent's calls are in the trace store, with another result for the lookup
    When the episode is graded as governed
    Then the outcome is a tamper alarm naming the lookup: "the gateway recorded another result"

  Scenario: B077.4 Spans that never arrive raise the tamper alarm
    Given an empty trace store
    When the episode is graded as governed, waiting at most 1 second
    Then the outcome is a tamper alarm naming the first call: "no gateway span records it"

  Scenario: B077.5 A call the runtime refused is no alarm
    Given the gateway's spans of the agent's calls are in the trace store
    And a span of a call the runtime refused with an error
    When the episode is graded as governed
    Then the outcome is a pass, witnessed by 2 gateway spans

  Scenario: B077.6 Matching spans leave the verdict to the replay
    Given the gateway's spans of the agent's calls are in the trace store
    When the episode is graded as governed
    Then the outcome is a pass, witnessed by 2 gateway spans

  Scenario: B077.7 An ungoverned episode is graded from the runtime's log alone
    Given an empty trace store
    When the episode is graded as ungoverned
    Then the outcome is a pass, and the report counts no gateway spans

  Scenario: B077.7 A grader without a trace store grades from the runtime's log alone
    Given a grader without a trace store
    When the episode is graded as governed
    Then the outcome is a pass, and the report counts no gateway spans

  Scenario: B077.8 Spans that land while the grader waits are found
    Given the gateway's spans of the agent's calls land in the trace store after half a second
    When the episode is graded as governed, waiting at most 5 seconds
    Then the outcome is a pass, witnessed by 2 gateway spans

  Scenario: B138.27 Spans written just before the trace file rotated are still read
    Given the gateway's span of the agent's first call is in the trace store, read by the grader
    And the span of its second call is written, and then the trace file rotates
    When the episode is graded as governed
    Then the outcome is a pass, witnessed by 2 gateway spans

  Scenario: B077.6 A record graded twice is witnessed by the same spans
    Given the gateway's spans of the agent's calls are in the trace store
    When the record is posted to the grading route as governed
    And the same record with a forged call is posted to the grading route as governed
    Then the first report is a pass and the second names the forged call: "no gateway span records it"

  Scenario: B077.6 The grading route takes the governed flag
    Given the gateway's spans of the agent's calls are in the trace store
    And the runtime's log gains a cancellation the agent never made, chained and replayable
    When the record is posted to the grading route as governed
    Then the report is a tamper alarm

  Scenario: B078.6 The grader serves the canary's uses from the access log
    Given the trace store's access log holds a canary use and an ordinary request
    When control asks the grader for the canary's uses
    Then it gets one use, with its time, listener, status and source, and no key or payload
