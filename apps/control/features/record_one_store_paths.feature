Feature: Control's paths read and write a run through the store HABITAT_STORE names
  The live control app, people's answers and approvals, a learning loop's lab and a baseline
  condition's measurement take a run's log, its archives, the artefacts and the reports from
  the store, never from the data directory. Played offline with the fake services, once on
  in-memory stores and once on a throwaway Postgres. Design note 150 §7 and §8, amendment of
  20 Nov 2026 (B150.51, B150.52).

  Scenario: B150.51 The live control serves the followed run from the store
    Given the store holds a run with a graded episode, and the data directory is empty
    When the live control app is built on the store
    Then the followed run, its log, its run card and its episode's archive are served from the store
    And the data directory holds nothing

  Scenario: B150.51 A person's answer and a decision land in the store
    Given the store holds a run with an open request for a person and a gate waiting for a decision
    When a person answers the request and decides the gate through the live control app
    Then both are appended to the run's log in the store, chained to its head
    And the data directory holds nothing

  Scenario: B150.52 A learning loop's lab plays through the store
    Given the reference workspace's offline lab with the fake services on the store
    When one learning loop is played
    Then its log, its episodes' archives, the artefacts it made and its lab report are in the store
    And the data directory holds no run's log, archives, artefacts or lab report

  Scenario: B150.52 A baseline condition is measured through the store
    Given the reference workspace with the fake services on the store
    When a baseline condition is measured
    Then the condition's run, its log and its episodes' archives are in the store
    And the data directory holds no run's log, archives or artefacts, only the baselines log
