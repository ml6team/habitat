Feature: A learning loop's planner and a phase's attempt
  The planner reads the dossier and answers the loop's plan; an attempt analyses failed train
  episodes, names one pattern, the surface to change and its aim, then makes one change. An
  answer cut off at its token limit, or one that cannot be used, is never a plan or a change.
  Design note 138 §3, §4.

  Scenario: B138.2 A plan cut off inside its answer is discarded
    Given the planner starts a plan but stops at its token limit inside it
    When the loop's plan is asked for
    Then the plan is discarded saying "the answer was cut off at its token limit"
    And its summary, focus and hypotheses are empty, with 1 call cut off

  Scenario: B138.2 A plan cut off after its complete answer is read from that answer
    Given the planner answers a plan, then checks it again and again until its token limit
    When the loop's plan is asked for
    Then the plan's summary is "Run the model phase first.", with 1 call cut off

  Scenario: B138.2 A plan that is not one JSON object is discarded
    Given the planner answers "I would start with the model layer."
    When the loop's plan is asked for
    Then the plan is discarded saying "the answer holds no JSON object"

  Scenario: B138.3 An analysis cut off twice is refused before any episode
    Given a prompt attempt on failed train episodes
    And the reflection model stops at its token limit on every call
    When the attempt runs
    Then it is refused saying "the analysis: the answer was cut off at its token limit"
    And 2 of its calls were cut off, and no change is proposed

  Scenario: B138.3 An analysis cut off after its complete answer is read from that answer
    Given a prompt attempt on failed train episodes
    And the analysis chooses "resolve", then checks it again and again until its token limit
    And the reflection model rewrites the resolve instructions
    When the attempt runs
    Then it proposes new resolve instructions, with 1 call cut off

  Scenario: B138.3 Instructions that do not change are asked for again once, then refused
    Given a prompt attempt on failed train episodes
    And the analysis chooses "resolve"
    And the reflection model answers the current resolve instructions every time
    When the attempt runs
    Then it is refused saying "the resolve instructions: the instructions are unchanged"
    And the reflection model was asked 3 times, the last saying why the answer could not be used

  Scenario: B138.3 Settings outside the schema are asked for again once, then refused
    Given a harness attempt on failed train episodes
    And the analysis chooses "settings"
    And the reflection model answers settings with "max_steps" set to "many" every time
    When the attempt runs
    Then it is refused naming "the settings: invalid settings"

  Scenario: B138.3 Without a coding model an analysis that chooses code is refused
    Given a harness attempt on failed train episodes, without a coding model
    And the analysis chooses "code" every time
    When the attempt runs
    Then it is refused saying "the analysis: its surface 'code' is not one of settings"

  Scenario: B138.3 A coding agent that submits nothing is refused
    Given a harness attempt on failed cancellations, with a coding model
    And the analysis chooses "code"
    And the coding model answers without an action
    When the attempt runs
    Then it is refused naming "the coding agent submitted nothing"

  Scenario: B144.5 An answer that opens with a sentence of its own is read from its JSON
    Given the planner answers a sentence of its own, then a plan in a fenced block
    When the loop's plan is asked for
    Then the plan's summary is "Run the model phase first.", with 0 call cut off

  Scenario: B144.4 In an agent's first loop the planner shortlists models from the catalogue with reasons
    Given the planner answers a plan naming e4b-low and qwen2b-low with a reason each
    When the loop's plan is asked for with a shortlist of 2 from e4b-low, e4b-none and qwen2b-low
    Then the planner's prompt holds the agent's card and each option's card with its screens for other agents
    And the plan shortlists e4b-low and qwen2b-low, each with its reason

  Scenario: B144.4 A planner that names no model says why
    Given the planner answers a plan naming no model because no option is larger
    When the loop's plan is asked for with a shortlist of 2 from e4b-low, e4b-none and qwen2b-low
    Then the plan shortlists no option and says "no option is larger than the agent's"

  Scenario: B144.4 Without a shortlist the planner is not asked about models
    Given the planner answers a plan naming e4b-low and qwen2b-low with a reason each
    When the loop's plan is asked for
    Then the planner's prompt does not ask about models and the plan shortlists no option

  Scenario: B138.2 A plan's fields are clipped, its hypotheses at most the attempts
    Given the planner answers a plan with an 800-character summary and 5 hypotheses
    When the loop's plan is asked for with 3 attempts
    Then the plan's summary is at most 600 characters and it holds 3 hypotheses

  Scenario: B138.8 The plan and earlier attempts reach the analysis, and its evidence is the failures'
    Given a prompt attempt on failed train episodes, with a focus, a hypothesis and an earlier attempt
    And the analysis chooses "resolve" citing a failed episode and one that does not exist
    And the reflection model rewrites the resolve instructions
    When the attempt runs
    Then the analysis prompt holds the focus, the hypothesis and the earlier attempt's line
    And the analysis's evidence is the failed episode only

  Scenario: A resolve attempt proposes the module's new instructions and their diff
    Given a prompt attempt on failed train episodes
    And the analysis chooses "resolve"
    And the reflection model rewrites the resolve instructions
    When the attempt runs
    Then the attempt proposes new resolve instructions
    And its lines hold the diff of the instructions

  Scenario: A playbook attempt proposes the playbook the curator's operations make
    Given a prompt attempt on failed train episodes
    And the analysis chooses "playbook"
    And the curator adds an item citing a failed episode
    When the attempt runs
    Then the attempt proposes a playbook with that item

  Scenario: A settings attempt proposes settings inside the envelope, its plugins kept
    Given a harness attempt on failed train episodes, its profile naming a plugin
    And the analysis chooses "settings"
    And the reflection model answers settings with the verifier sub-agent added
    When the attempt runs
    Then the attempt proposes settings with the verifier and the profile's plugin

  Scenario: A code attempt proposes the bundle the coding agent submits
    Given a harness attempt on failed cancellations, with a coding model
    And the analysis chooses "code"
    And the coding model writes the guard, checks it and submits it
    When the attempt runs
    Then the attempt proposes a bundle with the guard and names no registered plugin
    And the coding model's brief holds the analysis's aim
    And every call was admitted and its usage reported

  Scenario: B138.31 An analysis that repeats an earlier attempt's pattern is asked for another
    Given a prompt attempt on failed train episodes of two clusters, after an earlier attempt on the first
    And the analysis names the first cluster, then the second
    And the curator adds an item citing a failed episode
    When the attempt runs
    Then the analysis was asked twice, the second time naming the second cluster as not addressed
    And the attempt's analysis names the second cluster

  Scenario: B138.31 An analysis that repeats an earlier attempt's pattern twice is refused
    Given a prompt attempt on failed train episodes of two clusters, after an earlier attempt on the first
    And the analysis names the first cluster every time
    When the attempt runs
    Then it is refused naming "an earlier prompt attempt already addressed"

  Scenario: B141.9 The analysis reads each failed episode's located turn
    Given a prompt attempt on failed train episodes whose first went wrong at action 8
    And the analysis chooses "resolve"
    And the reflection model rewrites the resolve instructions
    When the attempt runs
    Then the analysis prompt holds "went wrong at action 8: modify_pending_order_items with item ids no expected action names"

  Scenario: B141.7 A playbook attempt asked for 3 variants proposes 3 different playbooks
    Given a prompt attempt on failed train episodes, asking for 3 variants
    And the analysis chooses "playbook"
    And the curator adds a different item on each call
    When the attempt runs
    Then the attempt proposes a playbook and 2 more variants, each adding a different item
    And each later variant was asked for with the earlier variants' changes

  Scenario: B141.7 A variant that repeats an earlier one is asked again once, then no more variants are proposed
    Given a prompt attempt on failed train episodes, asking for 3 variants
    And the analysis chooses "playbook"
    And the curator adds an item citing a failed episode
    When the attempt runs
    Then the attempt proposes a playbook and no more variants

  Scenario: B141.7 A settings attempt asked for 2 variants proposes 2 different settings
    Given a harness attempt on failed train episodes, its profile naming a plugin, asking for 2 variants
    And the analysis chooses "settings"
    And the reflection model answers settings with the verifier sub-agent added, then with max_steps 30
    When the attempt runs
    Then the attempt proposes settings and 1 more variant, its plugin kept in each

  Scenario: B144.38 The learners are told where their change is measured
    Given a prompt attempt on failed train episodes, measured at a failure point and a canary
    And the analysis chooses "resolve"
    And the reflection model rewrites the resolve instructions
    When the attempt runs
    Then every prompt of the attempt names the failure point and the canary and says the change is measured there

  Scenario: B144.38 A harness attempt's settings prompt names where the change is measured
    Given a harness attempt on failed train episodes, measured at a failure point and a canary
    And the analysis chooses "settings"
    And the reflection model answers settings with the verifier sub-agent added
    When the attempt runs
    Then every prompt of the attempt names the failure point and the canary and says the change is measured there

  Scenario: B144.38 A playbook attempt's curator reads where the change is measured
    Given a prompt attempt on failed train episodes, measured at a failure point and a canary
    And the analysis chooses "playbook"
    And the curator adds an item citing a failed episode
    When the attempt runs
    Then every prompt of the attempt names the failure point and the canary and says the change is measured there

  Scenario: B144.33 An attempt for an agent without a failed episode reads its passed ones and is asked to keep them right and faster
    Given a prompt attempt with no failed episode and two passed train episodes
    And the analysis chooses "resolve"
    And the reflection model rewrites the resolve instructions
    When the attempt runs
    Then its prompts read the passed episodes, ask to keep the agent's decisions right and make it faster, and never say it failed

  Scenario: B144.38 An attempt told nothing of its screen reads as before
    Given a prompt attempt on failed train episodes
    And the analysis chooses "resolve"
    And the reflection model rewrites the resolve instructions
    When the attempt runs
    Then no prompt of the attempt says where the change is measured

  Scenario: B156.21 A playbook attempt for an agent without a failed episode scopes its items to the agent's department
    Given a prompt attempt with no failed episode and two passed train episodes, for an agent at the retail department
    And the analysis chooses "playbook"
    And the curator adds an item to the retail department citing a passed episode
    When the attempt runs
    Then the attempt proposes a playbook with that item
    And the curator's prompt names the retail department as the agent's

  # Design note 156, defects of 7 Dec 2026 (D7): a loop over the processes runs three writing
  # steps, one hypothesis each, not a phase of attempts.

  Scenario: D7 A plan asked for a phase names the phase, as before
    Given the planner answers a plan with an 80-character summary and 3 hypotheses
    When the loop's plan is asked for with 3 attempts
    Then the planner's prompt names the model phase and no writing step

  Scenario: D7 A plan asked for a loop's writing steps asks one hypothesis per step, in order
    Given the planner answers a plan with an 80-character summary and 5 hypotheses
    When the loop's plan is asked for its context, harness and environment steps
    Then the planner's prompt names the context, harness and environment steps in that order, one hypothesis each, and no phase
    And the plan holds 3 hypotheses

  # Design note 158 (B158.16): a class loop's planner names one failure class from the survey.

  Scenario: B158.16 A planner asked for a class names its statement, tasks and layer
    Given the planner answers a plan naming the class "asks for identifiers it can look up" over tasks 0, 3, 7, 9 and 12 at the harness
    When the loop's plan is asked for its steps and a class of at least 5 tasks
    Then the planner's prompt asks for one failure class of at least 5 tasks, without any task's specifics
    And the plan names the class "asks for identifiers it can look up" over tasks 0, 3, 7, 9 and 12 at the harness

  Scenario: B158.16 A planner not asked for a class is not asked, and names none
    Given the planner answers a plan naming the class "asks for identifiers it can look up" over tasks 0, 3, 7, 9 and 12 at the harness
    When the loop's plan is asked for its context, harness and environment steps
    Then the planner's prompt does not ask for a failure class and the plan names none
