Feature: The sandbox hosts a plugin's hooks, one call per fresh container
  The worker's plugin entry point checks the source with the shared rules before executing
  anything, runs it with restricted builtins and allow-listed module views, calls one hook on
  copies of its inputs, and answers with the decision as data. Design note 051.

  Scenario: B051.1 The worker refuses source the rules refuse, before executing any of it
    Given plugin source that imports os and would write a marker when loaded
    When the worker is asked to call its on_call hook
    Then the answer is a refusal under the rule "import"
    And no marker was written

  Scenario: B051.1 An allowed module exposes only its allow-listed names at run time
    Given plugin source whose on_call returns the names json exposes
    When the worker is asked to call its on_call hook
    Then the names are only those the rules allow for json

  Scenario: B051.7 The seed plugin repairs a schema-wrapped argument
    Given the seed plugin "argument_repair"
    When the worker calls its on_call hook on find_member with a schema-wrapped query
    Then the decision is the call with the query "ada@example.org"

  Scenario: B051.4 A hook that raises is reported as data, not a worker crash
    Given plugin source whose on_call raises a KeyError
    When the worker is asked to call its on_call hook
    Then the answer reports the hook's error and no decision

  Scenario: The worker reports which hooks a plugin defines
    Given the seed plugin "argument_repair"
    When the worker loads it
    Then it reports the hooks "on_call"

  @docker
  Scenario: B051.12 The seed plugin's hook runs under gVisor and leaves nothing behind
    Given the seed plugin "argument_repair"
    When its on_call hook is called under runsc on find_member with a schema-wrapped query
    Then the decision is the call with the query "ada@example.org"
    And the container no longer exists

  @docker
  Scenario: B051.13 A hook that never returns is stopped at the wall clock
    Given plugin source whose on_call loops forever
    When its on_call hook is called under runsc with a two second wall clock
    Then it is reported as a timeout
    And the container no longer exists
