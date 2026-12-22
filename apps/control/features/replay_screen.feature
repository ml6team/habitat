Feature: The replay screen on the stack
  A diagnosis carries each graded episode's located turn from the grader, and offers a screen
  its failure points of the kinds one decision shows and as many canaries at most. The stack's
  screen asks the rollout's `/step` again at every point, the start once and each variant
  `asks` times, as the point's seat and with each arm's configuration, and the grader judges
  every answer; no session opens. The services are fakes. Design note 141 §1, §2.

  Scenario: B141.6 A point whose episode the run never archived fails the screen's step
    Given a diagnosis on fake services with a wrong write on task "1" and a decisive write on task "3"
    When a point naming an episode the run never played is screened
    Then the screen fails naming that episode
    And the rollout's step was never asked

  Scenario: B141.6 A rollout that cannot answer stops the screen as the infrastructure's
    Given a diagnosis on fake services with a wrong write on task "1" and a decisive write on task "3"
    And a rollout whose step answers 503
    When the diagnosis's points are screened with one variant
    Then the screen stops as the infrastructure's failure

  Scenario: B141.6 A spent gateway budget stops the screen's step for its budget
    Given a diagnosis on fake services with a wrong write on task "1" and a decisive write on task "3"
    And a rollout whose step answers that the agent's key is past its gateway budget
    When the diagnosis's points are screened with one variant
    Then the screen's step stops for the gateway budget of "agent.gus.resolve"

  Scenario: B141.9 A diagnosis carries each graded episode's turn and the points a screen may ask
    Given a diagnosis on fake services with a wrong write on task "1" and a decisive write on task "3"
    And the grader locates a missing write on task "2"
    When the start is diagnosed
    Then the diagnosis names the located turn of each of its three episodes
    And its points are the wrong write on task "1", then the decisive write on task "3"

  Scenario: B141.6 The start is asked once per point and each variant as often, without a session
    Given a diagnosis on fake services with a wrong write on task "1" and a decisive write on task "3"
    When the diagnosis's points are screened with two variants, asking three times
    Then the rollout's step was asked 18 times and no session opened during the screen
    And every ask carried the recorded prefix before its turn and the episode's triage label
    And every ask's models carried the run's meter tag under the work "screen"
    And the first variant fixes the wrong write and breaks the decisive write, the second does neither
    And both variants' answers hold the same start answers
    And the screen counts the tokens of every answer

  Scenario: B144.10 The judge gets each point's due write and the calls its prefix made, and every answer is on record
    Given a diagnosis on fake services with a wrong write on task "1" and a decisive write on task "3"
    When the diagnosis's points are screened with two variants, asking three times
    Then every judge request named the point's due write and the calls its prefix made
    And each ask's answer is on record beside its class, in ask order

  Scenario: B141.6 The asks run concurrently, at most eight at once
    Given a diagnosis on fake services with a wrong write on task "1" and a decisive write on task "3"
    When the diagnosis's points are screened with two variants, asking three times
    Then more than one and at most 8 steps were in flight at once

  Scenario: B141.6 A team point is asked as its seat, with that seat's own artefacts
    Given a diagnosis on fake services with a wrong write on task "1" and a decisive write on task "3"
    And the wrong write on task "1" was Jun's, after Gus handed over
    When the diagnosis's points are screened with one variant
    Then the asks at task "1" played Jun with Jun's own context for both arms
    And the asks at task "3" played Gus with each arm's context
