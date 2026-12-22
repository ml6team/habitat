Feature: The model frontier over the services
  A frontier run plays one role's arms on batches of fresh selection tasks through the
  services, an option per module, drops what the rule drops, picks by the utility and records
  it all in the run, every episode on the meter. The services are fakes; no model is called.
  Design note 106.

  Scenario: B106.1 A model choice naming a module the agent lacks is refused
    Given the agent "gus" with modules triage and resolve
    When an episode is asked to run with the option "lite-low" for the module "planner"
    Then it is refused naming the module "planner"
    And no session was opened

  Scenario: B106.1 An option the profile does not declare is refused
    Given the agent "gus" with modules triage and resolve
    When a frontier spec names the option "giant" for the role "resolve"
    Then it is refused naming the option "giant"

  Scenario: B106.2 A frontier run without a utility file is refused
    Given a workspace without constitution/utility.yaml
    When a frontier run starts
    Then it is refused naming "utility.yaml"

  Scenario: B106.4 Each module runs on its own option and the episode records the map
    Given the agent "gus" with modules triage and resolve
    When an episode runs with the option "lite-low" for "triage" and none for "resolve"
    Then the triage endpoint is the role "agent.gus.triage@lite-low" and the resolve endpoint the profile's own
    And the episode's start records the options {"triage": "lite-low"}

  Scenario: B106.10 A later role is searched on the earlier role's pick
    Given a frontier spec over the roles "triage" then "resolve" with options "lite-low" and "flash-low"
    And the fake rollout resolves every task when triage runs on "flash-low"
    When the frontier run finishes
    Then triage's pick is "flash-low"
    And every episode of resolve's search ran triage on "flash-low"

  Scenario: B106.3 A batch the meter cannot admit stops the run for its budget
    Given a frontier spec over the role "resolve" with options "lite-low" and "flash-low" and a budget of 0.05 euros
    When the frontier run plays
    Then it stops for its budget before a batch the cap cannot hold
    And it picks among the arms that survived

  Scenario: B106.11 A frontier run records its batches, drops and pick, with the digests and the meter
    Given a frontier spec over the role "resolve" with options "lite-low" and "flash-low"
    When the frontier run finishes
    Then the run holds each batch, each drop and the pick, naming the split lock's and the draw's digests
    And every episode's spend is on the meter under the model layer's work
