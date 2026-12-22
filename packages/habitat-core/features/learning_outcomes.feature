Feature: Learning that shows in outcomes
  A loop's agent is ranked by the visits it fails over every play of its start; a visit ended by
  the loop guard, the context window or the step limit is the seated agent's failure; a visit
  named out of reach is not worked on; a positive change is adopted when the visits it targets
  pass more often with it, replayed with and without it. Design note 156.

  Scenario: B156.1 A visit named out of reach is not ranked and makes no point
    Given three plays where the cancelled trip's Bank visit failed at Fatima in every play, and Dev's cancelled trip visit in one
    When the agents are ranked with the cancelled trip's Bank visit out of reach
    Then Fatima has no failure pattern and no failure point, and Dev ranks first

  Scenario: B156.2 With one play the ranking and the points are the first play's located failures
    Given one play where Jun failed twice and Dev once, and the Bank visit ended by the loop guard
    When the agents are ranked
    Then Jun ranks first with 2 failures, Fatima has none, and Jun's failure points are that play's 2 located failures

  Scenario: B156.3 An ending by the customer or the infrastructure is nobody's failure
    Given three plays where the Bank visit failed with no located failure, ended by the customer, a counterpart error and a transfer
    When the agents are ranked
    Then Fatima has no failure pattern

  Scenario: B156.4 A visit failed in every play ranks its agent above more failures in one play
    Given three plays where Kai's Telecom visit failed in every play, and Dev's three Airline visits failed in the first play only
    When the agents are ranked
    Then Kai ranks first, its pattern failed in 3 of 3 plays, and Dev second

  Scenario: B156.5 A visit failed with a different kind in each play is one pattern
    Given three plays where Dev's cancelled trip visit failed as a missing write, a transfer and a wrong write
    When Dev's failure patterns are read
    Then Dev has one pattern, the cancelled trip at the Airline, failed in 3 of 3 plays with those three kinds

  Scenario: B156.6 Failure points come from the reproducible patterns, one play at a time, at most four
    Given three plays where Dev's cancelled trip and shopping trip visits failed in every play, and Dev's travel abroad visit in one
    When Dev's failure points are chosen
    Then they are 4: the cancelled trip's and the shopping trip's of the first play, then both of the second play
    And none is from travel abroad

  Scenario: B156.7 An ending by the loop guard is the seated agent's failure, with no point
    Given three plays where the Bank visit failed with no located failure, ended by the loop guard, the context window and the step limit
    When the agents are ranked
    Then Fatima ranks first, Fatima's pattern the cancelled trip at the Bank failed in 3 of 3 plays as an ending
    And Fatima has no failure point
    And the learners' words for it read "the cancelled trip's Bank visit ended by the loop guard, the context window and the step limit, in 3 of 3 plays"

  # B156.9 to B156.11 are replaced by design note 157's B157.4 to B157.7 (the sign test and
  # the margin): features/adoption_error_rate.feature.

  Scenario: B156.19 A model option faster by the sign test but slower on the mean is not adopted as faster
    Given a models screen of 1 failure point and 2 canaries where the option is as right as the start, faster by 1 second in 9 asks a point and slower by 60 in 1
    When it is decided
    Then it is not positive

  Scenario: B156.19 A harness change faster by the sign test keeps its efficiency route
    Given a harness screen of 1 failure point and 2 canaries where the change is as right as the start, faster by 1 second in 9 asks a point and slower by 60 in 1
    When it is decided
    Then it is positive on the efficiency route

  Scenario: B156.18 The final checkpoint's minutes a play are the longest recorded run of the processes
    Then with runs of the processes of 30, 51 and 76 minutes the final checkpoint's minutes a play are 76
    And with none recorded, or all shorter than 35 minutes, they are 35
