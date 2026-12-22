Feature: The lab runner model in control
  A run whose spec names a lab runner calls it for every learner and the designer, and for
  nothing it tests; the harness bridge serves a local agent harness as an OpenAI-compatible
  endpoint. Design note 142.

  Scenario: B142.3 The harness bridge refuses to start for a harness that is not installed
    When the harness bridge starts for "codex" on a machine without it
    Then it refuses naming "codex"

  Scenario: B142.4 A harness call that fails answers 502 with its error
    Given the harness bridge for "claude_code" whose harness exits with an error
    When a chat completion is asked of it
    Then it answers 502 with the harness's error and no text

  Scenario: B169.12 A refusal of the harness's provider is answered as a refusal, not as a failure to retry
    Given the harness bridge for "claude_code" whose provider refuses the call
    When a chat completion is asked of it
    Then it answers 400 saying "the lab runner's provider refused", and no text

  Scenario: B169.30 The harness runs with an environment of its own, and none of the host's keys or settings
    Given a host environment with a provider key, a base URL, a config directory, the user's name and the user's path
    When the bridge's runner runs a command that prints its environment
    Then the command saw the home, the user's name, the path and the settings that keep the user's instructions and memory out, and nothing else
    And it ran in the empty directory it was given

  Scenario: B142.5 A completion runs the harness once, headless, with no tools, in an empty directory
    Given the harness bridge for "claude_code" whose harness answers "the plan" with its usage
    When a chat completion with a system message and two turns is asked of it
    Then the harness ran once, in an empty directory, with every tool off and no session kept
    And it read the messages as one prompt, the system message as its system prompt
    And the bridge answers "the plan" with the usage the harness reported

  Scenario: B142.5 The bridge runs Claude Code at the effort it was started with (design note 144 §3)
    Given the harness bridge started at effort "high" for "claude_code", its harness answering "the plan"
    When a chat completion is asked of it
    Then the harness ran at effort "high"
    And a claude_code harness call without an effort names none

  Scenario: B142.5 Codex and Cursor run headless the same way
    Then the codex harness runs read-only with no repository check, its model from the route
    And the cursor harness prints its answer as JSON, its model from the route

  Scenario: B142.6 A run with a lab runner calls it for every learner and the designer, and for nothing it tests
    Given settings whose run names the lab runner "claude-code"
    Then the reflection, coding and designer endpoints are those roles on "claude-code"
    And the agents', the customer's, the judges' and the person's endpoints are their own routes

  Scenario: B142.9 A run without a lab runner calls the profile's own learner routes
    Given settings whose run names no lab runner
    Then the reflection, coding and designer endpoints are the roles' own routes

  Scenario: B142.8 The run records its lab runner
    Given a phased spec that names the lab runner "claude-code"
    When it runs on the synthetic world
    Then its plan records the lab runner "claude-code" and its model

  # Design note 156, defects of 7 Dec 2026 (D6): the designer forces a tool call, which no harness reads.

  Scenario: D6 A completion that forces no tool keeps its prompt as it was
    Given the harness bridge for "claude_code" whose harness answers "the plan" with its usage
    When a chat completion offering the tool "propose" without forcing it is asked of it
    Then the harness read the prompt as it was asked

  Scenario: D6 A completion that forces a tool asks the harness for that tool's arguments as one JSON object
    Given the harness bridge for "claude_code" whose harness answers "the plan" with its usage
    When a chat completion forcing the tool "propose" is asked of it
    Then the harness's prompt ends by asking for the arguments of "propose" as one JSON object in a json block, with the tool's schema
