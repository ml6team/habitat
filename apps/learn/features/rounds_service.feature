Feature: The learn service runs a round's learner, and a round resumes where it stopped
  Control posts a round (its command, its request, the job API's token) and polls its state;
  the learn service runs `python -m habitat_learn` for it, keeps its checkpoint, and stores
  its result. A learner whose job API stops answering stops with 75 instead of scoring
  failures. Design note 072.

  Scenario Outline: B072.1 A round that cannot run is refused before any learner starts
    Given a learn service
    When a round is posted <what>
    Then it is refused naming <problem>
    And no learner started

    Examples:
      | what                                              | problem                 |
      | under the id "..escape"                           | the round id            |
      | with the command "train"                          | the command             |
      | with a context request missing its agent          | the request             |
      | with a context request and no job API token       | the job API's token     |

  Scenario Outline: B072.2 A job API that stops answering stops the learner with 75
    Given a context round whose job API <fails> after 2 episodes
    When the learner runs
    Then it exits with 75
    And no episode was scored for the failure

    Examples:
      | fails                          |
      | refuses connections            |
      | answers 401                    |
      | answers 503                    |

  Scenario: B072.2 A refused episode is still a scored failure
    Given a context round whose job API refuses one episode with 422
    When the learner runs
    Then it exits with 0
    And that episode scored 0

  Scenario: B072.7 A round stopped mid-way resumes after its last finished iteration
    Given a context round with a scripted job API and reflection model, and a checkpoint directory
    And the job API stops answering in the round's third iteration
    When the learner runs, stops with 75, and runs again on the same checkpoint
    Then the second run proposes no candidate again that the first run had accepted
    And over both runs the round proposes what an uninterrupted round proposes

  Scenario: B072.11 A finished round answers its stored result and starts nothing
    Given a learn service that finished round "context-job-1"
    When the round is posted again
    Then the answer is succeeded with the stored result
    And no learner started again

  Scenario: B072.11 A round running for the same attempt starts nothing
    Given a learn service running round "context-job-1" for an attempt
    When the round is posted again for the same attempt
    Then the answer is running
    And one learner is running

  Scenario: B072.11 A new attempt stops the earlier learner and starts on the same checkpoint
    Given a learn service running round "context-job-1" for an attempt
    When the round is posted for a new attempt
    Then the earlier learner was stopped
    And a new learner started on the round's checkpoint

  Scenario Outline: B072.12 A learner's exit decides the round's state
    Given a learn service running round "context-job-1" for an attempt
    When the learner exits with <code>
    Then the round is <state>

    Examples:
      | code | state                                              |
      | 0    | succeeded, with the result stored                  |
      | 75   | interrupted                                        |
      | 1    | failed, with the tail of its standard error        |

  Scenario: B072.12 The stored round holds neither the request nor the token
    Given a learn service that finished round "context-job-1"
    When the round's directory is read
    Then no file in it holds the model key or the job API's token

  Scenario: B072.3 A learn service that restarted does not know a running round
    Given a learn service running round "context-job-1" for an attempt
    When the learn service restarts
    Then the round is unknown to it
    And its checkpoint is kept
