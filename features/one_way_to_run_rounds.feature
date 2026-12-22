Feature: The documents name one way to run rounds
  After note 121 a person learns from the README, the apps' READMEs and the web app that rounds
  run inside experiments, and is never told to run a removed command. The files are read as
  text. Design note 121.

  Scenario: B121.7 No document points at a removed command
    When the README, every app's README and the web app's sources are read
    Then none mentions "habitat improve", "make improve-", "make autopilot" or "jobs submit improve"
    And the design notes, which record history, are not checked

  Scenario: B121.7 The README names experiments as the way to run rounds
    When the README is read
    Then its table of what to run names "habitat experiment" for running rounds on any layer
