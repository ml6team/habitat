Feature: Control tests plugins in the sandbox, runs only cleared plugins, and records who approved what
  Control registers plugin artefacts, runs every suite through the sandbox runner and records
  the result as the system, resolves a profile's plugins before every episode it runs, and
  refuses any plugin a person has not approved outside a quarantined round. Design notes 052
  and 053.

  Background:
    Given the library desk workspace with fake services and a sandbox runner that runs the real suite runner

  Scenario: B052.3 A plugin with no suite in the constitution is refused without a sandbox call
    Given a plugin "phone_format" with no suite in the constitution
    When control tests it
    Then the test is refused saying a person writes the suite first
    And the sandbox runner was not called
    And no test was recorded

  Scenario: B052.5 A report naming another suite than the constitution's is refused
    Given a sandbox runner that holds another workspace's suite
    When control tests the seed plugin "argument_repair"
    Then the test is refused naming "another suite"
    And no passing test was recorded

  Scenario: B051.1 Source the rules refuse is recorded as refused without a sandbox call
    When control tests a candidate of "argument_repair" that imports subprocess
    Then a refused test is recorded by the system naming "import"
    And the sandbox runner was not called

  Scenario: B053.3 The gate rejects a harness candidate adding a plugin no person approved
    Given robin's seed context and profile are active
    And the seed plugin "argument_repair" passed its suite
    And a harness candidate naming it, proposed by the code proposer
    When the gate is asked on the harness layer
    Then it rejects on the envelope naming "not approved by a person"
    And no episode ran

  Scenario: B109.14 The gate rejects a plugin that climbed the ladder but that no person approved
    Given robin's seed context and profile are active
    And the seed plugin "argument_repair" passed its suite and climbed the ladder
    And a harness candidate naming it, proposed by the code proposer
    When the gate is asked on the harness layer
    Then it rejects on the envelope naming "not approved by a person"
    And no episode ran

  Scenario: B053.3 A person's proposal adding an unapproved plugin is refused before anything is recorded
    Given robin's seed context and profile are active
    And the seed plugin "argument_repair" passed its suite
    When a person proposes settings naming it
    Then the proposal is refused naming "not approved by a person"

  Scenario: B053.4 A plain episode whose profile names an unapproved plugin is refused before a session opens
    Given robin's seed context and profile are active
    And the seed plugin "argument_repair" passed its suite
    When an episode runs robin with a profile naming it
    Then it is refused naming "not approved by a person"
    And no session was opened

  Scenario: B053.5 A round's job may add only a plugin that passed its suite
    Given robin's seed context and profile are active
    And the seed plugin "argument_repair" is registered but untested
    When a code round's job runs a profile naming it
    Then the job is refused naming "has not passed its suite"
    When control tests the seed plugin "argument_repair" through the job API
    And a code round's job runs a profile naming it
    Then the episode ran with the plugin's source in the rollout request

  Scenario: B053.6 A person approves a plugin only on a passing test of the current suite
    Given the seed plugin "argument_repair" is registered but untested
    When a person approves it
    Then nothing is recorded and the answer says to test it first
    When control tests the seed plugin "argument_repair"
    And the constitution's suite gains a scenario
    And a person approves it
    Then nothing is recorded and the answer names another suite
    When control tests the seed plugin "argument_repair"
    And a person approves it
    Then the approval is recorded by the person naming the passing test

  Scenario: B053.7 An approved plugin's profile at the gate carries the plugin to the sealed arms
    Given robin's seed context and profile are active
    And the seed plugin "argument_repair" is approved
    And a harness candidate naming it, proposed by the code proposer
    When the gate is asked on the harness layer with the full sealed set
    Then the validation episodes sent the plugin's source to the rollout
    And the sealed request's candidate arm carries the plugin
    And the incumbent arm carries none
