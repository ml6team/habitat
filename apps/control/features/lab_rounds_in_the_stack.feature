Feature: A layers run's rounds run their learner in the learn service and resume after a restart
  Replaces `rounds_in_the_stack.feature`: the round behaviours of notes 072 and 073 hold for
  the only rounds left, a layers run's steps. In the stack a step's round serves its job API
  on the network it shares with learn, posts the round to the learn service and records what
  comes back, exactly as a native round does. A resumed run replays the episodes its round
  already ran and records nothing twice. The services are fakes. Design notes 072, 073,
  102 and 121.

  Scenario: B121.4 Without a learn service the stack refuses a layers run with learning layers
    Given an orchestrator in a container whose services name no learn service
    When a layers experiment with a prompt layer is submitted
    Then it is refused naming the learn app, and nothing is queued

  Scenario: B121.4 An environment layer needs the envsearch environment in the image
    Given an orchestrator in a container whose services name a learn service
    And whose image does not name the envsearch environment
    When a layers experiment with an environment layer is submitted
    Then it is refused naming envsearch, and nothing is queued

  Scenario: B121.4 With a learn service and envsearch the stack queues a layers run
    Given an orchestrator in a container whose services name a learn service
    And whose image names the envsearch environment in HABITAT_ENVSEARCH_PYTHON
    When a layers experiment with prompt, harness and environment layers is submitted
    Then it is queued

  Scenario Outline: B121.4 A step whose learner is gone exits 75 and records nothing of the round
    Given a layers run whose prompt step's round is on a learn service that <answers>
    When the lab job runs
    Then it exits with 75
    And the run records no proposal, evaluation or step for the round

    Examples:
      | answers                       |
      | reports the round interrupted |
      | no longer knows the round     |
      | cannot be reached             |

  Scenario: B121.4 A step whose learner failed interrupts the run for a defect
    Given a layers run whose prompt step's round is on a learn service that reports the learner failed
    When the lab job runs
    Then the step is recorded as "failed" with the learner's failure
    And the run is interrupted for a defect and the job exits non-zero

  Scenario: B121.4 A round through the learn service records what a native round records
    Given a scripted learner that proposes a better context after four episodes
    When a layers run's prompt step runs once through the learn service and once with a subprocess learner
    Then both runs record the same proposals, evaluations and step

  Scenario: B121.4 A resumed run's round replays the episodes it already ran
    Given a layers run stopped after its prompt step's learner ran 3 episodes
    When the lab job runs again and the learner asks for the same 3 episodes and 2 more
    Then the rollout ran 5 episodes in all
    And the round's evaluations count 5 episodes

  Scenario: B121.4 A round recorded in part is completed without duplicates
    Given a layers run whose prompt step's round recorded its proposals and not its evaluations
    When the lab job runs again
    Then the run holds each proposal and each evaluation of the round once

  Scenario: B121.4 In the stack the job API listens on the learning network
    Given HABITAT_JOBS_HOST names control's address on the learning network
    When a layers run's round serves its job API
    Then the job API listens on that address, and the learner is given it

  Scenario: B121.4 A round's episodes carry the round's id
    Given a scripted learner that proposes a better context after four episodes
    When a layers run's prompt step runs through the learn service
    Then every episode the round ran is started with the round's id
