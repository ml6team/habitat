Feature: The trace record's pure rules: a span's kind, its derived columns, and a turn
  A stored span is an OpenTelemetry span, nothing renamed; the kind of call, its run, episode
  and tokens are derived once from what it carries, and an episode's turns are read from its
  calls in order of start and never stored. Design note 150 §4 and §5.

  Scenario: B150.3 A span that carries the sealed mark is known as sealed
    Given a model span with the attribute "habitat.sealed" set to "true"
    Then the span is sealed

  Scenario: B150.24 Listing and discovery calls are in no turn
    Given the calls of a recorded episode with a tools/list and a server/discover span among them
    When its turns are read
    Then no turn holds a call that is not a model call or a tool call

  Scenario: B150.24 A tool call with no turn of its agent before it opens one of its own
    Given a tool call of "agent.dev" before any model call
    When its turns are read
    Then turn 1 is the agent "dev" with 1 call and no part

  Scenario: B150.24 A failed model call with no answered call of its role after it is a turn of its own, marked failed
    Given an answered call of "agent.dev.resolve" and then a failed call of "agent.dev.resolve"
    When its turns are read
    Then there are 2 turns
    And turn 2 is marked failed

  Scenario: B150.24 An answered model call opens a turn and a failed one before it is its attempt
    Given a failed call of "agent.dev.resolve" and then an answered call of "agent.dev.resolve"
    When its turns are read
    Then there is 1 turn
    And turn 1 holds 2 calls, the failed one first
    And turn 1 is not marked failed

  Scenario: B150.24 A tool call belongs to its agent's open turn, and the customer's turns are marked
    Given the timeline customer, triage, resolve, tool, customer, resolve, tool, tool of the agent "dev"
    When its turns are read
    Then the turns' speakers are "customer, agent, agent, customer, agent"
    And the turns' parts are "-, triage, resolve, -, resolve"
    And the turns' counts of calls are "1, 1, 2, 1, 3"
    And the turns are numbered from 1

  Scenario: B150.24 A team's seats follow each other in one episode
    Given the timeline of a team: "gus" triages and hands over by a tool call, then "jun" triages and resolves
    When its turns are read
    Then the turns' agents are "gus, jun, jun"
    And the hand-over is a call of turn 1

  Scenario: B150.24 Calls are read in order of start whatever order they arrive in
    Given the timeline customer, triage, resolve, tool, customer, resolve, tool, tool of the agent "dev"
    And the calls are shuffled
    When its turns are read
    Then the turns' counts of calls are "1, 1, 2, 1, 3"

  Scenario Outline: B150.22 The kind of a call is derived by one rule
    Given a span of scope "<scope>" with the attributes "<attributes>"
    Then its kind is "<kind>"

    Examples:
      | scope           | attributes                                  | kind    |
      | habitat.control | habitat.episode=e1                          | episode |
      | agentgateway    | gen_ai.operation.name=chat                  | model   |
      | agentgateway    | gen_ai.usage.input_tokens=12                | model   |
      | agentgateway    | mcp.method.name=tools/call                  | tool    |
      | agentgateway    | mcp.method.name=tools/list                  | other   |
      | agentgateway    | http.path=/healthz                          | other   |

  Scenario: B150.22 A span with the new attributes names its run, case and episode itself
    Given a model span with "habitat.run" "run-a", "habitat.case" "case-1", "habitat.episode" "ep-1" and the meter's tag "run-a/work-1/ep-1"
    Then its derived run is "run-a", its work "work-1", its episode "ep-1" and its case "case-1"

  Scenario: B150.23 A recorded model span without the new attributes takes its run and episode from the meter's tag
    Given a model span with only the meter's tag "run-b/round-2/ep-9"
    Then its derived run is "run-b", its work "round-2", its episode "ep-9" and its case unset

  Scenario: B150.23 A meter's tag without an episode names none
    Given a model span with only the meter's tag "run-b/learner/-"
    Then its derived run is "run-b", its work "learner", its episode unset and its case unset

  Scenario: B150.23 A recorded tool span takes its run, episode and case from its env session
    Given a tool span with only the session "s-77", which is the session of episode "ep-4" of run "run-c" in case "case-c"
    Then its derived run is "run-c", its work unset, its episode "ep-4" and its case "case-c"

  Scenario: B150.22 A call failed when its status is an error, or a model call has no HTTP status
    Given a model span with status "error"
    Then it is derived as failed
    Given a model span with no "http.status"
    Then it is derived as failed
    Given a tool span with no "http.status" and status "unset"
    Then it is not derived as failed

  Scenario: B150.22 A span turned into OTLP and back is the span received
    Given the recorded spans of one episode as the collector wrote them
    When each is read as a span and written back as OTLP
    Then every span equals the one received, attribute for attribute
    And a model span's four token counts, model and role equal its attributes'

  Scenario: B150.20 The episode's trace context and headers come from its run, case and episode
    Given the run "run-a", the case "shopping_trip~j1#12" and the episode "ep-1"
    When the trace headers are made
    Then they are "habitat-run", "habitat-case", "habitat-episode" and "traceparent"
    And the trace id is the first 32 hex characters of the SHA-256 of "run-a/ep-1" and the root span's id the next 16
    And the traceparent says sampled
    And the same episode id in the run "run-b" gives another trace id

  Scenario: B150.20 A model endpoint and a tool client send the same four headers
    Given the run "run-a", the case "case-1" and the episode "ep-1"
    When the headers are added to a model endpoint that already sends the meter's tag
    Then the endpoint sends the four headers and still the meter's tag

  Scenario: B150.21 The episode's root span has the computed ids and no parent
    Given the run "run-a", the case "case-1" and the episode "ep-1" of agent "dev" in department "airline"
    When its root span is made from the episode's start and end
    Then the span is named "habitat.episode", has the computed trace and span ids and no parent
    And its kind is "episode" and its derived run, case and episode are the episode's
