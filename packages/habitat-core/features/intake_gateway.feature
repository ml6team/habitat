Feature: The adapters server is the intake role's alone
  A staged source holds every case before partitions exist, held-out cases included. So the
  `adapters` server is granted to one role, `intake`, that no harness agent holds, and the
  intake key reaches no server of the harness. Design note 163 §7, note 160 §2.

  Scenario: B163.11 No harness role may call the adapters server
    Then no role of the harness's agents may call any tool of the target "adapters"

  Scenario: B163.11 The intake role may call the adapters server and no harness server
    Then the role "harness.intake" may call every tool of the target "adapters"
    And the role "harness.intake" may call no tool of any other harness target

  Scenario: B163.11 The render grants the adapters target to the intake key alone
    Given a render with the harness servers and the adapters server named
    Then the configuration holds a target "adapters" whose rule names the intake role alone
    And a key entry "tools.harness.intake" whose only role is the intake role
