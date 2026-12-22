Feature: The proof run's spec, as proposed
  The reference workspace holds the proof run's spec as a proposal (design note 145, part 1,
  B145.6): the Telco and Kai, the prompt layer alone, the lab runner, hosted-equivalent euros,
  the one-candidate calibration, three seeds; its hosted fallback; and the profiles of its
  calibration ladder's larger rungs. Nothing here runs a model: the synthetic world, the fakes
  and the files themselves.

  Scenario: B145.6 The dry run on the synthetic world registers, optimises one prompt candidate, plays blocks and ends with one of the three endings
    Given the reference workspace's proposed spec "proof-telco-context"
    When it is simulated on the command line
    Then its run registered on the one-candidate calibration before anything else
    And it recorded the prompt layer's start with the lab runner "claude-code" and froze one prompt candidate
    And every block it played held 10 tasks and was started before it was played
    And it ended graduated, stopped for futility or inconclusive at the cap
    And the report's first line says how it ended
    And the report gives the write-required split, and its euros as hosted-equivalent

  Scenario: B145.6 The proposed spec is the note's: one agent, one layer, the Telco's pool, three seeds
    Given the reference workspace's proposed spec "proof-telco-context"
    Then it compares the prompt layer alone for "kai" in "telecom" on the pool "telecom-full"
    And it names the lab runner "claude-code", the cost axis "tokens_priced_as_hosted", the seeds 0, 1 and 2 and the ladder "proof-telco-ladder"
    And its calibration "comparison-proof" is for blocks of 10, a cap of 200, futility 0.1 and 1 candidate
    And every rung of its ladder is a profile that accepts it

  Scenario: B145.6 Without the Telco's lineage the plan is refused, naming the lineage and the file
    Given the reference workspace's proposed spec "proof-telco-context", its ladder aside
    When its plan is asked for on the command line
    Then the plan is refused naming the baseline "telecom" and the file "constitution/baseline-conditions.yaml"

  Scenario: B145.6 Without the Telco's lineage a run is refused the same way, before anything is played
    Given the reference workspace's proposed spec "proof-telco-context", its ladder aside
    When it is run on the fakes
    Then the run is refused naming the baseline "telecom" and the file "constitution/baseline-conditions.yaml"
    And nothing was played

  Scenario: B145.6 With the proposed lineage and the env runtime, the plan resolves the draw and says what the condition needs
    Given the reference workspace's proposed spec "proof-telco-context", its ladder aside
    And the proposed lineage added to the copy's baseline conditions
    When its plan is resolved with an env runtime that lists the pool
    Then the plan draws 20 blocks of 10 from "telecom-full"
    And it says the condition will need 215 tasks and 430 episodes before a run can register

  Scenario: B145.6 With the proposed lineage and no env runtime, the plan says to start it
    Given the reference workspace's proposed spec "proof-telco-context", its ladder aside
    And the proposed lineage added to the copy's baseline conditions
    When its plan is asked for on the command line
    Then the plan says the pool "telecom-full" is listed by the env runtime

  Scenario: B145.6 The hosted fallback's spec is valid on the fast profile, with no lab runner, cost axis or ladder
    Given the reference workspace's proposed spec "proof-telco-context-hosted"
    Then it is accepted on the "fast" profile with no lab runner, no cost axis and no ladder
    And it asks the same question as the workstation's spec with the same statistics and budgets

  Scenario: B145.6 The ladder's larger rungs change the agent's model and nothing else
    Given the reference workspace
    Then the profiles "workstation_9b" and "workstation_35b" route every role but the agent's as "workstation_fast" does
    And their agents run on "qwen3.5-9b" and "qwen3.5-35b-a3b" from the workstation's llama.cpp servers
    And each has a serving plan without problems and declares the lab runner "claude-code"
