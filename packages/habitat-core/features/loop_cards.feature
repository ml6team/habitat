Feature: A learning loop's card and in-flight record carry only what measured its change
  A loop's figures come only from the measurement that adopted its change, never pooled over
  its episodes; a running confirmation or validation says so. Design note 140.

  Scenario: B140.1 A loop that adopted nothing has no figures on its card
    Given a phased loop whose one branch was not positive
    When its card is read
    Then the card names "Learning loop 2: context" and says nothing was adopted
    And the card has no arms and no gain

  Scenario: B140.2 A loop adopted by a validation shows the validation's figures, not its episodes pooled
    Given a phased loop that adopted a validation of two positive branches
    When its card is read
    Then the card's arms are the validation's start and combination on its items
    And the card's gain and interval are the validation's
    And the card says it was adopted by the validation

  Scenario: B140.10 A running validation's in-flight record names its phase and the steps it combines
    Given a phased loop whose validation of steps 2 and 4 has started
    Then its in-flight record has the phase "validate" and combines 2 and 4

  Scenario: B140.37 A running branch's in-flight record carries its attempt's aim and change
    Given a phased loop whose first intervention's branch has started after its proposal
    Then its in-flight record has the attempt's aim, pattern, surface and change

  Scenario: B140.1 An older loop that recorded its best branch's gain at its end shows no gain when nothing was adopted
    Given a phased loop from before note 139 whose end recorded its best attempt's gain without adopting it
    When its card is read
    Then the card has no arms and no gain

  Scenario: B140.7 A loop diagnosing before its plan is named by its number and layer
    Given the second loop of a chain diagnosing its start before its plan
    When its card is read
    Then the card names "Learning loop 2: context"
