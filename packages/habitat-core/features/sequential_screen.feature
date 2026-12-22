Feature: Sequential screens stop early when clear and go on when promising
  A screen asks in rounds of five and tests its paired wins and losses after each round with a
  sequential probability ratio test; it stops at a bound, goes on below ten asks or while
  promising, and stops at twenty. Design note 154 §4.

  Scenario: B154.8 A screen still between the bounds at the cap is not settled, never no better
    Given a screen of one failure point and one canary whose candidate won 4 and lost 2 in 20 asks a point
    When it is decided sequentially
    Then it is not positive, not settled, and its reason says "not settled after 20 asks a point"
    And its reason does not say "no gain" or "worse"

  Scenario: B154.7 A screen whose wins cross the bound stops and is better, recording its asks
    Given a screen of one failure point and one canary whose candidate won 6 and lost 0 in 10 asks a point
    When it is decided sequentially
    Then it is positive on the quality route, settled, and its reason names 10 asks a point
    And a screen with these counts asks no further round

  Scenario: B154.7 A screen between the bounds goes on below ten asks, and past ten only while promising
    Then a screen with 1 wins and 1 losses after 5 asks goes on
    And a screen with 1 wins and 1 losses after 10 asks stops
    And a screen with 3 wins and 1 losses after 10 asks goes on
    And no screen goes on at 20 asks

  Scenario: B154.7 The test keeps its error rate: under no difference at most 5% of screens end better
    Then for 1 to 15 discordant pairs a round, a change no better ends better in at most 5% of screens
    And a change whose pairs are wins 8 times in 10 ends better in most screens with 8 or more pairs a round
