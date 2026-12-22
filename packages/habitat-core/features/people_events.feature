Feature: Requests to people and their answers are events
  Work routed to a person is a request in the log; each answer names its request, and a
  request is answered once. In the lab a simulated person may answer in a person's place,
  only where the request allows it, and never as a real person. Design note 060.

  Scenario: B060.1 Only the system raises a request
    Given a run with a supervised recommendation for "ava"
    When an agent raises a request on the decision
    Then checking the log reports "request_by_system_only" at that event

  Scenario: B060.2 A decision subject names a gate decision
    Given a run with a supervised recommendation for "ava"
    When the system raises a request on a decision at a seq that is not a gate decision
    Then checking the log reports "unknown_subject" at that event

  Scenario: B060.3 An answer names a request that exists
    Given a run with a supervised recommendation for "ava"
    When a person promotes the decision naming a seq that is not a request
    Then checking the log reports "unknown_request" at that event

  Scenario: B060.4 A request is answered once
    Given a run with a supervised recommendation for "ava"
    And an open request on the decision that a real or a simulated person may answer
    And a person declined the decision naming the request
    When a simulated person reviews an episode naming the same request
    Then checking the log reports "request_closed" at that event

  Scenario: B060.5 An answer fits its request's subject
    Given a run with a handed-off case for "ava"
    And an open request on the case that a real or a simulated person may answer
    When a person declines a gate decision naming the case's request
    Then checking the log reports "answer_does_not_fit" at that event

  Scenario: B060.6 A simulated person answers only where the request allows it
    Given a run with a supervised recommendation for "ava"
    And an open request on the decision that only a real person may answer
    When a simulated person declines the decision naming the request
    Then checking the log reports "answerer_not_allowed" at that event

  Scenario Outline: B060.7 A simulated person's answer always names a request
    Given a run with <subject> for "ava"
    When a simulated person <answers> without naming a request
    Then checking the log reports "simulated_needs_request" at that event

    Examples:
      | subject                     | answers               |
      | a supervised recommendation | declines the decision |
      | a handed-off case           | reviews the case      |

  Scenario Outline: B060.8 People's events are recorded by people
    When an envelope holding <event> is built for <actor>
    Then the event is refused

    Examples:
      | event                    | actor              |
      | an episode review        | an agent           |
      | an episode review        | the system         |
      | an acknowledgement       | the grader         |
      | an acknowledgement       | a learner          |
      | a plugin approval        | a simulated person |
      | a constitution change    | a simulated person |

  Scenario: B060.9 An answer to a subject with an open request names it
    Given a run with a supervised recommendation for "ava"
    And an open request on the decision that a real or a simulated person may answer
    When a person promotes the decision without naming the request
    Then checking the log reports "request_not_named" at that event

  Scenario: B060.10 Only the system withdraws a request
    Given a run with a supervised recommendation for "ava"
    And an open request on the decision that a real or a simulated person may answer
    When a person withdraws the request
    Then checking the log reports "withdrawal_by_system_only" at that event

  Scenario: B060.11 Judges' scores are recorded by the system
    Given a run with a graded train episode for "ava"
    When a judge's score on the episode is recorded by an agent
    Then checking the log reports "evaluation_by_system_only" at that event

  Scenario: B060.12 A simulated person may promote where the request allows it
    Given a run with a supervised recommendation for "ava"
    And an open request on the decision that a real or a simulated person may answer
    When a simulated person promotes the decision naming the request
    Then the log checks clean
    And the request is closed

  Scenario: B060.12 A simulated person may not promote without a request
    Given a run with a supervised recommendation for "ava"
    When a simulated person promotes the decision without naming a request
    Then checking the log reports "simulated_needs_request" at that event

  Scenario: B060.13 A simulated person clears a handed-off case through its request
    Given a run with a handed-off case for "ava"
    And an open request on the case that a real or a simulated person may answer
    When a simulated person reviews the case naming the request
    Then the log checks clean
    And the request is closed

  Scenario: B060.13 The system withdraws a request no person needs to answer
    Given a run with a supervised recommendation for "ava"
    And an open request on the decision that a real or a simulated person may answer
    When the system withdraws the request
    Then the log checks clean
    And the request is closed

  Scenario: B060.14 Envelopes recorded before the new fields keep their hash
    Given an episode completion, a grade, a promotion, a decline, a rollback and a plugin approval without the new fields
    Then each serialises without the new field names
    And each hashes as before
