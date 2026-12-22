Feature: Control keeps a context round's learner to the sections it may write
  The job API refuses a context that changes what only a person writes, or that cites
  episodes the round did not play on train; control records each candidate from the starting
  context and the candidate's sections; both callers search every module that runs; a person
  composes a new context with a reviewed digest, seeds from people's reviews and guides from
  the profile. Fake services; no model is called except a scripted one. Design note 107 §6, §7.

  Scenario: B107.2 A candidate that changes the digest is refused before any session
    Given a context round whose starting context has a retail digest
    When its learner asks for an episode with a context whose digest differs
    Then control answers 422 naming "digests"
    And no session was opened

  Scenario: B107.2 A candidate that changes the lessons is refused before any session
    Given a context round whose starting context has the lesson "Order ids start with #."
    When its learner asks for an episode with a context without lessons
    Then control answers 422 naming "lessons"
    And no session was opened

  Scenario: B107.2 A candidate that rewrites a person's item is refused before any session
    Given a context round whose starting context has the person's item "p1"
    When its learner asks for an episode with a context whose "p1" has another text
    Then control answers 422 naming "p1"
    And no session was opened

  Scenario: B107.3 A new item citing a validation episode is refused before any session
    Given a context round that has played the train episode "t1" and the validation episode "v1"
    When its learner asks for an episode with a context whose new item cites "v1"
    Then control answers 422 naming "v1"
    And no session was opened

  Scenario: B107.3 A new item citing a train episode of the round is served
    Given a context round that has played the train episode "t1"
    When its learner asks for an episode with a context whose new item cites "t1"
    Then control serves the episode

  Scenario: B107.3 A guide for a tool the agent's departments do not offer is refused
    Given a context round for an agent of the department "retail"
    When its learner asks for an episode with a context whose guide names "book_flight"
    Then control answers 422 naming "book_flight"

  Scenario: B107.17 Control records candidates from the starting context and their sections
    Given a context round whose starting context has a retail digest and a lesson
    And a learner that returns a candidate with a playbook item and a tool guide
    When control records the round
    Then the candidate's context holds the starting digest and lesson, the item and the guide
    And nothing is promoted

  Scenario: B107.15 The comparison's context layer searches every module that runs
    Given a comparison spec over the prompt layer for an agent whose department has processes
    When its context round is started
    Then the round's components are "playbook", "exemplars", "resolve", "tool_guides" and "triage"

  Scenario: B107.15 The exploratory runner's prompt step searches every module that runs
    Given a layers spec whose prompt step's agent has a department with processes
    When its context round is started
    Then the round's components are "playbook", "exemplars", "resolve", "tool_guides" and "triage"

  Scenario: B107.19 A digest whose coverage fails registers nothing
    Given a digest file for retail that leaves a clause uncovered
    When a person runs habitat context compose with it
    Then it is refused naming the uncovered clause
    And nothing is registered

  Scenario: B107.19 A person composes a new context
    Given a passing digest file for retail
    And a human's review of a train episode with the note "Check the delivery date first."
    And an active profile with a tool note for "get_order"
    And an active context with a lesson
    When a person runs habitat context compose with the digest, seeds from reviews, guides from the profile and drops lessons
    Then a context is proposed by a person with the improver "person"
    And it holds the digest, the person's item, the guide for "get_order" and no lessons
    And nothing is promoted

  Scenario: B107.20 A digest draft is written to a file and registers nothing
    Given a scripted model that drafts a digest for retail
    When a person runs habitat context digest draft for retail
    Then the draft is written to its file
    And nothing is registered
    And its model call carries a meter tag ending in "/digest/-"
