Feature: A round's job API keeps the round's allowance and never turns a failure into a score
  Control serves a round's episodes to its learner. It counts the round's graded episodes
  against the round's allowance, retries what the infrastructure breaks, and answers every
  other failure in a way the learner cannot take for a task's outcome. The services are
  fakes and the waits are recorded, not slept: no model is called. Design note 102.

  Scenario: B102.1 An episode past the allowance is refused before a session opens
    Given a context round with an allowance of 4 episodes
    And its job API has graded 4 episodes
    When the learner asks for an episode on a train task no attempt ran
    Then the job API answers 409 with the cause "allowance_spent"
    And no session was opened
    And the round's ledger still holds 4 episodes

  Scenario: B102.1 An episode an earlier attempt ran is answered from the record when the allowance is spent
    Given a context round with an allowance of 4 episodes
    And an earlier attempt of the round graded 4 episodes
    When the learner asks again for the first of them
    Then the job API answers with the recorded result
    And no session was opened

  Scenario: B102.2 A round too small to propose anything is refused
    Given a context round with a minibatch of 2 and 3 validation tasks
    When it is submitted with an allowance of 9 episodes
    Then it is refused naming the least allowance of 10 episodes
    And no learner was started

  Scenario: B102.2 A round that can pay for one whole iteration starts
    Given a context round with a minibatch of 2 and 3 validation tasks
    When it is submitted with an allowance of 10 episodes
    Then the learner was started

  Scenario: B102.3 A transient failure that persists is retried, then answered 503 and never graded
    Given a context round with an allowance of 10 episodes
    And a rollout that fails transiently on every attempt
    When the learner asks for an episode
    Then control tried the episode 5 times, waiting 2, 8, 30 and 60 seconds between attempts
    And the job API answers 503
    And nothing was graded and the round's ledger holds no episode

  Scenario: B102.3 A transient failure that clears becomes a graded episode
    Given a context round with an allowance of 10 episodes
    And a rollout that fails transiently twice and then plays the episode
    When the learner asks for an episode
    Then the job API answers with a graded episode
    And the round's ledger holds 1 episode

  Scenario: B102.4 Any other failure after the session opened is a defect, not a score
    Given a context round with an allowance of 10 episodes
    And a rollout that answers 500 once the session is open
    When the learner asks for an episode
    Then the job API answers 500 naming the rollout's error
    And nothing was graded and the round's ledger holds no episode

  Scenario: B102.4 An invalid candidate is still refused before any session
    Given a harness round with an allowance of 10 episodes
    When the learner asks for an episode with a profile outside the envelope
    Then the job API answers 422 naming the envelope's rule
    And no session was opened
