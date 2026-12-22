Feature: People answer requests through one door: the desk, the terminal, the scripted person
  Every handoff, waiting gate and sampled review raises a request; a real person answers
  with `habitat review`, `habitat requests answer`, `habitat approve` or the desk's review
  control on a live control, and in tests and offline runs the scripted person answers as a
  simulated person, through the same entry point. Design notes 059 and 061.

  Scenario: B061.2 The scripted person answers nothing only a real person may answer
    Given the workspace's routing lets only real people answer the review desk
    And a workspace run where "ava" handed off an episode
    When the scripted person answers the run's requests
    Then it exits 0 saying it skipped 1 request
    And the handoff's request is open

  Scenario: B063.1 A replay refuses every answer to a request
    Given a workspace run where "ava" handed off an episode
    When a client posts a review answer to a replay of it
    Then the answer is 405
    And the run's log is unchanged

  Scenario: B063.2 A live control refuses an answer without the person's token
    Given a workspace run where "ava" handed off an episode
    And control serves it live with a decisions token
    When a client posts a review answer to the handoff's request without the token
    Then the answer is 401
    And the run's log is unchanged

  Scenario: B063.2 The desk's review answers the request with the person's token
    Given a workspace run where "ava" handed off an episode
    And control serves it live with a decisions token
    When a client posts a review answer to the handoff's request with the token
    Then the answer is 200
    And the run's log gains EpisodeReviewed by a person naming the request and checks clean

  Scenario: B061.14 habitat review records a person's verdict, naming the open request
    Given a workspace run where "ava" handed off an episode
    When habitat review runs on the handed-off episode with the verdict "rework" and the note "Should have refunded."
    Then it exits 0
    And the run's log gains EpisodeReviewed by a person naming the request and checks clean

  Scenario: B061.14 habitat review of an episode no request asked about names none
    Given a workspace run where "ava" completed an episode without a handoff
    When habitat review runs on that episode with the verdict "ok" and the note "Fine."
    Then it exits 0
    And the run's log gains EpisodeReviewed by a person naming no request and checks clean

  Scenario: B061.11 habitat approve names the decision's open request
    Given a workspace run with a supervised recommendation for "ava" and its request
    When habitat approve runs for "ava" on the context layer
    Then it exits 0
    And the run's log gains ArtefactPromoted by a person naming the request and checks clean

  Scenario: B061.8 habitat requests lists what waits, by route and loop
    Given a workspace run where "ava" handed off an episode
    When habitat requests list runs on it
    Then it exits 0
    And it lists the handoff's request on the review desk, in the loop, open

  Scenario: B061.8 A working day on the floor raises a request for every handed-off case
    Given a synthetic town day for the workspace in which cases are handed off
    When the day runs
    Then every handed-off case has one request on the review desk, in the loop
    And every day's replay still matches the log

  Scenario: B061.13 The scripted person answers every handoff, waiting gate and sampled review
    Given the workspace's routing samples every one of "ava"'s episodes for review
    And a workspace run where "ava" handed off an episode
    And "ava" completed two more episodes without a handoff
    And a supervised recommendation for "ava" waits with its request
    When the scripted person answers the run's requests
    Then it exits 0
    And every request on the review desk and the gate is answered by "person.scripted" as a simulated person
    And the gate's candidate is the active context of "ava"
    And the run's log checks clean
    And the scorecard counts the answers as simulated, not as real people's
