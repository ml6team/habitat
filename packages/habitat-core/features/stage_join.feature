Feature: A comparison's log and its gate's log joined for the stage (design note 145 §2e)
  `make gate` records the sealed measurement, the gate's decision, the request to a person and
  the answer in the gate's own run. The stage reads one log: the two runs' events are joined in
  order of time, the gate's own RunStarted left out, every event named by its number renumbered.

  Scenario: B145.22 an empty gate log leaves the comparison's events as they were
    Given a comparison's log and a gate log that holds only its RunStarted
    When the two are joined
    Then the joined log holds the comparison's events, in order, under the comparison's run

  Scenario: B145.22 the gate's events join in order of time with their numbers renumbered
    Given a comparison's log and the log of the gate that followed it
    When the two are joined
    Then the joined log loads and holds every event of both but the gate's RunStarted, in order of time
    And the request names the joined number of the gate's decision
    And the promotion names the joined numbers of the request and of the decision
