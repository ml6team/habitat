Feature: The harness's port on the stack
  What a loop of the harness asks of its executor, answered by the stack: the learn service's
  agents through one way of running them (admitted, tagged, their spend recorded), the servers
  each is given, the workshop's bench built as an attempt's request is, a change set registered
  one surface after another, and the class queries counted in the record. Design note 159,
  step 3 (B159.54, B159.57, B159.58, B159.62, B159.64 to B159.66, B159.70). Offline: the
  journey fakes, a learn service that records what it is asked.

  Background:
    Given the stack executor of a harness experiment on fake services, with Dev's survey of tasks 0 and 5 played

  Scenario: B159.57 Each agent is given the reading servers, and only the tracker memory's writing address
    Then the diagnostic and the performance agent are given interactions, traces, metrics and memory at its reading address with read alone
    And the tracker agent is given memory at its writing address with every tool
    And the addresses are the environment's when it names them

  Scenario: B159.64 The plan's ask holds the ask's fields and nothing else
    When the performance agent is asked for a plan for Dev's class
    Then the learn service was asked at "/plan" with a body that is a plan's ask
    And the body names the diagnosis, its counts, the learning cases and the earlier results
    And the bench holds the context and the harness learner's requests on the learning visits, one variant and no coding model
    And the answer is the plan the service returned, with what its run used

  Scenario: B159.58 A learner on the bench sends the tag of the agent's run that calls it
    When the performance agent is asked for a plan for Dev's class
    Then every request on the bench sends the tag of the work "plan-1", as the agent's own models do
    When the performance agent is asked a second time for a change set
    Then every request on the bench sends the tag of the work "implement-1-a2", as the agent's own models do

  Scenario: B159.58 An agent the meter does not admit is asked nothing
    Given a meter that admits no agent
    When the performance agent is asked for a plan for Dev's class
    Then the answer's error starts with "not admitted" and the learn service was asked nothing

  Scenario: B159.52 An agent that fails answers with its error, not a failure of the service
    Given a learn service whose agents answer an error and nothing else
    When the performance agent is asked for a plan for Dev's class
    Then the answer holds the error and no plan
    When the diagnostic agent is asked
    Then the answer holds the error and no diagnosis

  Scenario: B159.65 A change set is registered one surface after another
    Given a performance agent that returns new resolve instructions and a new playbook item
    When the performance agent is asked for a change set
    Then the learn service was asked at "/implement" with a body that is a change set's ask, naming the plan and its record
    And two candidates were proposed in the run, the second on the first
    And the change set's candidate carries both changes, with each surface's lines

  Scenario: B159.54 A change the registry refuses is returned as refused, with no candidate
    Given a performance agent that returns a settings change with no settings
    When the performance agent is asked for a change set
    Then the change set has no candidate and says "the attempt returned no settings"

  Scenario: B159.62 The diagnostic agent's diagnoses are counted, and one whose query does not run is refused
    Given a diagnostic agent that returns two diagnoses, the second with a class query the record refuses
    When the diagnostic agent is asked
    Then the learn service was asked at "/diagnose" with the scope, the question and the servers
    And the answer holds the first diagnosis with its record and its counts, and the second as refused with the reason

  Scenario: B159.70 The tracker's entries are returned beside its error
    Given a tracker agent that wrote one entry and then failed
    When the tracker agent is asked
    Then the learn service was asked at "/track" with a body that is a tracker's ask, for experiment run 1
    And the answer holds the entry and the error

  Scenario: B159.61 The index is the memory server's, called at the writing address
    When the loop's index is asked for
    Then the memory server's index was called at the writing address with experiment run 1 and the loop
    And an index that fails is said, with nothing added

  # Design note 165: the pairing on the stack's own replays.

  Scenario: B165.2 On the stack, a pair read from a replay ahead holds each target's replays a side
    Given Dev's survey tasks replayed ahead 2 times with the start's configuration
    When the pair of Dev's survey tasks is replayed 2 times a side
    Then the stack played the pair's work with one configuration
    And each arm holds 2 replays of each task, the arm without the change from the replay ahead

  Scenario: B165.9 On the stack, a pair of fewer replays reads the first replays played ahead
    Given Dev's survey tasks replayed ahead 2 times with the start's configuration
    When the pair of Dev's survey tasks is replayed 1 times a side
    Then each arm holds 1 replays of each task, the arm without the change from the replay ahead
