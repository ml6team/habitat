Feature: The workbench's read contracts are fixed shapes
  Control serves an experiment, a case, an agent and a trace as projections with fixed
  shapes, whatever the store; the pages are built against recorded responses of them, and a
  replay serves the same ones from an export. Design note 150 §6 and §8.

  @checkout
  Scenario: B150.10 An export whose log's chain is broken is not loaded
    Given a copy of the recorded export in which one line of a run's log is changed
    When the export is loaded
    Then it is refused and the refusal names the run's log

  Scenario: B150.43 Every endpoint of the read contracts is in the contract document with its response model
    When the contract document is made
    Then it holds each of the read contracts' routes with its response model
    And each takes only GET

  @checkout
  Scenario: B150.43 A recorded response of each endpoint validates against its model
    Given the recorded responses of the workbench's fixture
    Then each validates against its endpoint's response model
    And each written back from its model is the recorded file

  @checkout
  Scenario: B150.32 The recorded export loads into the in-memory stores with its spans
    Given the recorded export of an experiment with four learning loops
    When the export is loaded
    Then its five runs are stored, each log verifies, and the experiment has a baseline condition and loops 1 to 4
    And every archive a kept grade names is read by its digest
    And the episode with recorded spans has its model and tool calls, read as turns
    And a learning loop's report is stored

  @checkout
  Scenario: B150.32 A single run's directory loads as today, with no trace
    Given a run's directory as the data volume lays it out
    When the directory is loaded
    Then its run is stored with its archives, and the trace record holds nothing
