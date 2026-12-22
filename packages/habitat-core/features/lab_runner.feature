Feature: The lab runner model
  The lab's own model, every learner's, is a route of its own per profile, served beside the
  models under test and named by a run's spec: a local agent harness through the harness
  bridge or an API on local and workstation profiles, a model endpoint on cloud profiles.
  Design note 142.

  Scenario: B142.2 A harness lab runner on a profile whose agents do not run on its own servers is refused
    Given a models file with a Claude Code lab runner for the fast profile
    When the workspace is loaded
    Then it is refused naming "lab_runners.fast.claude-code"

  Scenario: B142.2 A lab runner on an undeclared backend is refused
    Given a models file with a lab runner for the workstation_fast profile on the undeclared backend "nowhere"
    When the workspace is loaded
    Then it is refused naming "lab_runners.workstation_fast.claude-code"

  Scenario: B142.2 The reference workspace declares a harness and an API lab runner on its local and workstation profiles
    Given the reference workspace
    Then the "workstation_fast" profile declares the lab runners "anthropic" and "claude-code"
    And the "local" profile declares the lab runners "anthropic" and "claude-code"
    And the "fast" profile declares no harness lab runner

  Scenario: B142.7 The gateway serves every learner role on every lab runner, with the role's own key
    Given the reference workspace
    When the gateway plan is built for the workstation_fast profile
    Then it serves "reflect.gepa@claude-code", "reflect.code@claude-code" and "design.envsearch@claude-code"
    And the key of "reflect.gepa" may call "reflect.gepa@claude-code"
    And no agent, customer, judge or person route is served on a lab runner

  Scenario: B142.7 A harness lab runner is reached at the bridge, an API one at its provider, and no key is written
    Given the reference workspace
    When the gateway plan is built for the workstation_fast profile
    Then the rendered "reflect.gepa@claude-code" calls the openAI provider at the bridge's address
    And the rendered "reflect.gepa@anthropic" calls the anthropic provider
    And the rendered configuration holds no provider key

  Scenario: B142.1 A spec naming a lab runner its profile does not declare is refused naming lab_runner
    Given a layers spec whose lab_runner is "codex"
    When it is checked against the workstation_fast profile
    Then the spec is refused naming "lab_runner"

  Scenario: B142.9 A spec without a lab runner keeps its digest
    Then a layers spec without lab_runner dumps no lab_runner field
