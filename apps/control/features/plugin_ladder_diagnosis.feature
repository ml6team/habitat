Feature: The plugin ladder reads the loop's diagnosis
  A learning loop diagnoses its start once. When an earlier step of the loop adopted a change,
  the harness step's incumbent is another configuration, and the plugin ladder looked its
  diagnosis up by that configuration and found none: a plugin citing the loop's own failure was
  refused as "not a cluster this round routed to harness code" (the fifth memory experiment,
  loop 2). Design note 156, defects of 7 Dec 2026 (D9); offline.

  Scenario: D9 With nothing diagnosed the ladder reads no diagnosis
    Given a loop that diagnosed nothing
    When the plugin ladder looks up the diagnosis of the configuration after the context step
    Then it reads no episodes, clusters or tools

  Scenario: D9 The ladder reads the incumbent's own diagnosis when it has one
    Given a loop that diagnosed its start and then the configuration after the context step
    When the plugin ladder looks up the diagnosis of the configuration after the context step
    Then it reads the diagnosis of the configuration after the context step

  Scenario: D9 After an earlier step adopted, the ladder reads the loop's diagnosis of its start
    Given a loop that diagnosed its start only
    When the plugin ladder looks up the diagnosis of the configuration after the context step
    Then it reads the diagnosis of the start
