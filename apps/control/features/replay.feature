Feature: Recorded runs replay anywhere, read-only
  habitat replay serves a recorded event log through the same API and
  frontend a live run uses, with no keys, models or database. Design note 005.

  Scenario: B005.1 A tampered log is not served
    Given a sample log whose event 5 was edited
    When habitat replay starts on it
    Then it exits with code 2
    And the message names seq 5

  Scenario: B005.2 Replay is read-only
    Given replay is serving the sample log
    When a client sends POST, PUT, PATCH and DELETE requests
    Then every answer is 405
    And the log is unchanged

  Scenario: B005.3 Replay needs no keys, models or database
    Given an environment with no keys, no model endpoint and no database
    When replay serves the sample log
    Then the API answers and the frontend is served

  Scenario: B005.4 Paging past the head is empty, not an error
    Given replay is serving the sample log
    When events after a seq beyond the head are requested
    Then the page is empty

  Scenario: B005.5 Speed divides simulated time
    Given two clock ticks eight simulated minutes apart
    When the stream is scheduled at speed 8
    Then the second tick is sent one real second after the first

  Scenario: B005.6 Events between ticks keep their order and carry no delay
    Given three events between two clock ticks
    When the stream is scheduled at speed 1
    Then those three events carry no delay and keep their order

  Scenario: B005.7 The API's state is the Python fold
    Given replay is serving the sample log
    When the state is requested
    Then it equals the fold of the sample log

  Scenario: B005.8 The API documents itself
    Given replay is serving the sample log
    When the OpenAPI document is fetched
    Then it documents the run, events, state and stream routes
    And it includes the envelope and state schemas

  Scenario: B005.9 The frontend is optional
    Given replay is serving the sample log with a built frontend
    Then the root path serves the frontend's index page
    But with api-only the root path answers 404 and the API still answers

  # Design note 055, amendment of 21 Oct 2026: the Overview's run and baseline cards.

  Scenario: B055.11 A replay of one log lists that run alone and no baseline
    Given replay is serving the sample log
    When the runs and the baselines are requested
    Then the runs list the sample run alone, marked as followed
    And the baselines list none

  Scenario: B055.11 Directories that are not runs are never listed
    Given a data volume with two runs and the directories scheduler, artefacts, baselines and dev
    When the runs of the data volume are listed
    Then they list the two runs only, the one changed last first and followed

  Scenario: B055.15 Only a log that grew is folded again
    Given a data volume with two runs
    When the runs of the data volume are listed twice, the older run's log growing in between
    Then the grown run comes first the second time, with its new events
    And only the grown log was folded again

  Scenario Outline: B055.20 A name that is not a run in the data volume has no detail
    Given a data volume with two runs and the directories scheduler, artefacts, baselines and dev
    When the detail of "<name>" is requested
    Then it answers 404

    Examples:
      | name         |
      | baselines    |
      | scheduler    |
      | ../secrets   |
      | no-such-run  |

  Scenario: B055.21 A run in the data volume has its detail
    Given a data volume with two runs and the directories scheduler, artefacts, baselines and dev
    When the detail of "dev-fast-older" is requested
    Then it answers with the run's card and its graded episodes
    And with the judges' scores per agent configuration its episodes ran under

  Scenario: B143.39 A baseline condition being measured has its episodes in flight in its detail
    Given a baseline condition's run part-way through its episodes
    Then its detail says what is in flight: the episodes started and completed so far

  Scenario: B143.39 A baseline condition whose every episode has ended has nothing in flight
    Given a baseline condition's run whose every episode has ended
    Then its detail says nothing is in flight

  # Design note 126 §4: the page groups the lab and names the floor by the environments.

  Scenario: B126.4 A bare replay serves no environment
    Given replay is serving the sample log
    When the organisation is requested
    Then it lists no environment

  Scenario: B126.4 Control serves the workspace's environments for the page
    Given control is serving the sample log with the reference workspace's organisation
    When the organisation is requested
    Then it lists the environment "commerce-demo" named "Agentic commerce (demo)"
    And its units are retail, airline, telecom and banking_knowledge, and its process is commerce

  # Design note 143 (B143.22): the Workplace map reads the constitution: each store's seats.

  Scenario: B143.22 Control serves the constitution's teams and departments for the Workplace map
    Given control is serving the sample log with the reference workspace's organisation
    When the organisation is requested
    Then the Shop's team is listed with Gus at the front desk and Jun and Lena among its roles
    And every department is listed with its name, title and icon
    And it lists no scenario until control reads the environment's layout

  # Design note 129: the model view reads the workspace's model routes and options.

  Scenario: B129.1 A bare replay serves no model routes
    Given replay is serving the sample log
    When the model routes are requested
    Then they list no profile and no agent

  Scenario: B129.1 Control serves the workspace's model routes for the page
    Given control is serving the sample log with the reference workspace's model routes
    When the model routes are requested
    Then every agent of the workspace has its modules' routes under "workstation_fast"
    And the "workstation_fast" options are listed for every agent

  # Design note 145 §2d: replay is the demo, so a replay draws the town the live page draws.

  @checkout
  Scenario: B145.15 A replay given a directory of declarations serves its organisation
    Given replay is started on the back office's run with its directory as the workspace
    When the organisation is requested
    Then its departments are listed with their function, requester and organisation
    And its processes are listed with their steps

  Scenario: B145.15 A replay given a workspace serves its organisation and scenarios
    Given replay is started on the sample log with the commerce demo as the workspace
    When the organisation is requested
    Then its environment and its four departments' functions are listed
    And its scenarios are listed

  Scenario: B145.15 A replay refuses a directory whose organisation does not load
    Given a directory whose org.yaml declares a department without a name
    When habitat replay checks the sample log with that directory as the workspace
    Then it exits with code 2
