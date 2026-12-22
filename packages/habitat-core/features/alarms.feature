Feature: The key canary is refused at the gateway and raises an alarm for a person
  A fake credential planted where a careless design would leak it is a key the gateway
  knows only by its hash. Any use of it is refused and marked in the access log; each use
  becomes one on-the-loop request on the alarms route that only a real person answers.
  Design note 078.

  Scenario: B078.3 The canary is rendered as a hash that grants nothing
    Given the reference workspace and its tool lock
    And a key canary
    When the gateway configuration is rendered
    Then the canary appears only as its SHA-256 hash, in the models and the tools key lists
    And its keys carry the canary mark, no badge and no model
    And both listeners refuse any key with the canary mark
    And the access log marks the canary

  Scenario: B078.3 The refusal rule is rendered without a canary too
    Given the reference workspace and its tool lock
    When the gateway configuration is rendered
    Then no key carries the canary mark
    And both listeners refuse any key with the canary mark

  Scenario: B078.4 A use already raised is not raised again
    Given an access log with 2 canary uses and an ordinary request
    And a workspace run in which the first use was already raised
    When the uses are folded into alarm requests
    Then only the second use is requested

  Scenario: B078.5 A simulated person cannot acknowledge a canary alarm
    Given a workspace run with an open canary alarm
    When a simulated person acknowledges it
    Then checking the log reports "answerer_not_allowed" at that event

  Scenario: B078.6 Each canary use becomes an on-the-loop request on the alarms route
    Given an access log with 2 canary uses and an ordinary request
    And an empty workspace run
    When the uses are folded into alarm requests and recorded by the system
    Then the run holds 2 alarm requests, on the loop, for intervention, for a real person only
    And each names its use as the subject and says where the key was used
    And the log checks clean
    And both alarms are open

  Scenario: B078.7 An acknowledged alarm is no longer open
    Given a workspace run with an open canary alarm
    When a person acknowledges it
    Then the log checks clean
    And no alarm is open
