Feature: A layers step takes the round's own choice, trains on what it asks for, and resumes in step with the registry
  The stack executor runs a layer's round and reads what the round put forward under the
  gate's checks, and nothing else. Prompt and harness rounds train on the base tasks; the
  environment step trains on its search's variants and records how often they were played.
  A resumed run re-applies a promotion an interruption cut short, once. The learners, the
  search and the services are fakes: no model is called. Design note 102.

  Scenario: B102.6 A round whose best is the incumbent proposes nothing
    Given a layers run whose prompt round's best is the incumbent
    When the prompt step runs
    Then the step is "nothing_proposed" with the round's selection lines among its reasons
    And no candidate was played on the panel
    And the step's spend holds the round's episodes

  Scenario: B102.6 A round whose every candidate fails the gate's checks proposes nothing
    Given a layers run whose harness round proposed 3 candidates, none passing the gate's checks
    When the harness step runs
    Then the step is "nothing_proposed" with the round's selection lines among its reasons
    And no candidate was played on the panel

  Scenario: B102.7 After an environment promotion, prompt and harness rounds train on base tasks
    Given a layers run whose environment step was promoted with 2 variants
    When the next prompt step and the next harness step start their rounds
    Then each round's train items are the base train tasks only

  Scenario: B102.7 The environment step trains on its base tasks and its search's variants
    Given a layers run whose environment search found 2 variants
    When the environment step starts its round
    Then the round's train items are the base train tasks and the 2 variants

  Scenario: B102.13 A step records how often its curriculum was played
    Given a layers run whose environment round played variant "A" twice and variant "B" never
    When the environment step is recorded
    Then its exposure holds "A" with 2 episodes and "B" with 0
    And its reasons say variant "B" was never played

  Scenario: B102.4 A failed round interrupts the run for a defect
    Given a layers run whose harness learner exits 70
    When the harness step runs
    Then the step is recorded as "failed" with the learner's error and its spend
    And the run is interrupted for a defect, not finished

  Scenario: B102.4 A panel episode that hits a defect interrupts the run, and the baseline plays again
    Given a layers run whose rollout answers 500 on the baseline's first panel episode
    When the run starts
    Then the run is interrupted for a defect, with no baseline step recorded
    When it runs again
    Then the baseline is recorded once

  Scenario: B102.14 A resumed run re-applies a promotion an interruption cut short
    Given a layers run interrupted after its prompt step was recorded as promoted and before the promotion
    When it runs again
    Then the run registry's active context is the step's candidate before the next round starts

  Scenario: B102.14 Resuming twice promotes and adopts once
    Given a layers run interrupted after its environment step was recorded as promoted and before the promotion
    When it runs again, is interrupted before its next step, and runs again
    Then the log holds one promotion and one adoption for that step

  Scenario: B131.7 A prompt round searches the spec's components, in its order
    Given a layers run whose prompt layer names the components resolve, playbook
    When the prompt step runs
    Then the context round was asked to search resolve, playbook in that order

  Scenario: B131.8 A harness round whose components are settings alone searches no code
    Given a layers run whose harness layer names the components settings
    When the harness step runs
    Then the harness round was sent no coding endpoint

  Scenario: B131.14 A chained iteration starts from what it carried, as its run's seed
    Given a finished chained layers run whose prompt step was promoted
    When the next iteration runs from what it carried
    Then its plan's start is the carried start, with the promoted instructions
    And its log holds the carried context as its seed and passes the log's checks
