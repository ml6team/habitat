Feature: What the Experiment page says of the visits held out of reach (design note 156)
  A visit the experiment holds out of reach is named with its reason, so a reader knows why
  no loop works on it and what ceiling the tally has.

  Scenario: B156.1 the Experiment page names each visit held out of reach with its reason
    Given an experiment whose plan holds the cancelled trip's Bank visit out of reach
    When the Experiment page is drawn
    Then it says the cancelled trip's visit to the Bank is held out of reach, with its reason

  Scenario: B156.1 an experiment that holds no visit out of reach says nothing of it
    Given an experiment whose plan holds no visit out of reach
    When the Experiment page is drawn
    Then it says nothing is held out of reach
