Feature: The hand-over between an experiment's runs
  A finished run hands the next one its yields per stage as Beta counts, its effects per
  department and a learning-curve point per layer; the next run sizes its rounds from the
  yields. Pure functions on recorded events. Design note 105 (research 05, lessons 1, 4, 5).

  Scenario: B105.13 A run's hand-over holds its yields, effects per department and curve points
    Given a finished comparison run whose context round proposed 6 children and accepted 2
    And whose frontier kept 2 of 4 arms
    And whose context candidate gained 6 points on retail and 1 on telecom
    When its hand-over is folded
    Then the yield of GEPA children is Beta(3, 5)
    And the yield of frontier arms is Beta(3, 3)
    And the effects are 6 points on retail and 1 on telecom, never only their mean
    And the context layer has one curve point with its spend and its gain

  Scenario: B105.13 The next run sizes its round from the yields
    Given a hand-over whose GEPA children yield is Beta(3, 5)
    When the next run estimates how many proposals buy one accepted child
    Then it estimates 8 / 3 proposals per accepted child
