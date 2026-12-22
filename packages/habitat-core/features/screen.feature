Feature: The replay screen's score
  A screen asks the start and each variant again at recorded failure points and canaries; a
  fix is a failure point where the variant was right more often than the start, a break a
  canary where it was wrong more often. Design note 141 §2.

  Scenario: B141.2 A variant that fixes no failure point is screened out
    Given a screen of 4 failure points and 4 canaries
    When a variant is right as often as the start at every point
    Then it has 0 fixes and 0 breaks
    And it is screened out

  Scenario: B141.2 A variant that breaks more canaries than it fixes failure points is screened out
    Given a screen of 4 failure points and 4 canaries
    When a variant is right more often than the start at 1 failure point and less often at 2 canaries
    Then it has 1 fix and 2 breaks
    And it is screened out

  Scenario: B141.7 The variant with the most fixes less breaks is chosen, ties to the fewer tokens
    Given a screen of 4 failure points and 4 canaries
    When variant 1 fixes 2 and breaks 1, variant 2 fixes 2 and breaks 0 at 900 tokens, variant 3 fixes 3 and breaks 1 at 600 tokens
    Then variant 3 is chosen

  Scenario: B141.4 Fewer than two failure points of the kinds a screen judges run no screen
    Then a diagnosis with 1 wrong write and 3 missing writes has no screen
    And a diagnosis with 1 wrong write and 1 unwarranted transfer has a screen

  Scenario: B141.1 Only harness and playbook changes are screened
    Then a "settings", "code" or "playbook" change is screened
    And a "resolve", "triage" or "curriculum" change is not

  Scenario: B141.4 A screen asks only at decisions of the role the layers learn
    Then of a team diagnosis with 2 wrong writes by gus, 2 by jun and canaries by both, the screen for gus asks at gus's 2 failure points and gus's canaries only
