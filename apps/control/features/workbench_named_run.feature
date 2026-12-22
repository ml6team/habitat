Feature: The changed endpoints take a named run
  An experiment is several runs, so the endpoints that served the followed run alone take an
  optional run by its name; an archive answers for any run, since a digest is its own key; a
  run's verification map is read from the record's reports; and an agent's role says whom it
  asks only where the workspace declares a control. Design note 150 §1, §6 and §9.

  Scenario: B150.5 A sealed episode's turns and archive are unknown, and no store is asked
    Given a record in which a run holds an episode on the sealed split
    When the sealed episode's turns are asked of its run
    Then the answer is 404
    When the archive its grade names is asked
    Then the answer is 404
    And no archive and no call was read

  Scenario: B150.11 A name that is no run is refused on every changed endpoint
    Given the recorded experiment and two small runs
    When the run, the events, the episodes and an episode's turns are asked of a name that is no run
    Then every answer is 404

  Scenario: B150.11 An episode that is not in the named run is refused
    Given the recorded experiment and two small runs
    When an episode of one run is asked of another run
    Then the answer is 404

  Scenario: B150.17 Two runs holding the same episode id each answer with their own
    Given the recorded experiment and two small runs
    When the shared episode's turns are asked of each small run
    Then each answer is that run's own grade and archive
    And each run's events and episodes are its own

  Scenario: B150.11 Without a name the followed run answers
    Given the recorded experiment and two small runs
    When the run, the events and the episodes are asked without a name
    Then each answer is the followed run's, the newest learning loop with an episode

  Scenario: An archive answers for any run, by its digest
    Given the recorded experiment and two small runs
    When an archive that a run other than the followed one graded is asked
    Then it is served
    When a digest no grade names is asked
    Then the answer is 404

  Scenario: A run's verification map is read from the record's reports
    Given the recorded experiment and two small runs
    When a run without a verification map is asked for one
    Then the answer is 404
    Given a verification map stored for a run through the reports
    When that run's verification map is asked
    Then it is the map stored

  Scenario: An agent's role says whom it asks only where a control is declared
    Given the recorded experiment and two small runs
    When the organisation is asked
    Then no agent asks anyone
    Given an organisation document with a control on refunds above 200 euros
    When the organisation is asked
    Then the agent whose role may refund asks the controller above 200 euros
    And the answer names the role and no person

  Scenario: No telemetry link without a workspace that names one
    Given the recorded experiment and two small runs
    When the telemetry links are asked
    Then there is none

  Scenario: B150.37 An empty run is never followed while another holds an episode
    Given a data volume with an empty running run, an empty experiment run, a dev run with an episode and an experiment run with an episode
    Then the followed run is the experiment run with an episode
    Given a data volume with an empty running run and an empty experiment run
    Then the followed run is the empty running run
