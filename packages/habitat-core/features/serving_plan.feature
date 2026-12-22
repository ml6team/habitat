Feature: A local server's slots follow from the profile's routes and its pacing
  One sequence per repeated role (resolve, the customer) per parallel episode, and one spare
  sequence per model for the roles that call once (triage, the judges), so no role's saved
  prompt is evicted by another's. Design note 124 §1.

  Scenario: B124.1 A local backend whose server cannot hold its plan is refused
    Given a models file whose "local_fast" profile runs the agent on "qwen" and the customer and judges on "gemma"
    And the "ollama" backend runs 4 episodes at once
    And it declares a server with 3 sequences and 2 loaded models
    When the workspace is loaded
    Then it is refused naming "local_fast", "qwen", a need of 5 and the declared 3

  Scenario: B124.1 Too few loaded models are refused
    Given a models file whose "local_fast" profile runs the agent on "qwen" and the customer and judges on "gemma"
    And it declares a server with 8 sequences and 1 loaded models
    When the workspace is loaded
    Then it is refused naming "local_fast", "loaded", a need of 2 and the declared 1

  Scenario: B122.16 A simulator that needs a third loaded model is refused
    Given a models file whose "local_fast" profile runs the agent on "qwen" and the customer and judges on "gemma"
    And it declares a server with 8 sequences and 2 loaded models
    And a simulator "qwen2b" on the model "qwen2b"
    When the workspace is loaded
    Then it is refused naming "local_fast", "simulator", "qwen2b" and "loaded"

  Scenario: B124.2 A hosted backend cannot declare a server
    Given a vertex_ai backend that declares a server with 4 sequences and 2 loaded models
    When the models file is parsed
    Then it is refused naming "server"

  Scenario: B124.5 The plan counts repeated roles per parallel episode and one spare per model
    Given a models file whose "local_fast" profile runs the agent on "qwen" and the customer and judges on "gemma"
    And the "ollama" backend runs 4 episodes at once
    When the serving plan of "local_fast" is computed
    Then "qwen" needs 5 sequences for "resolve" and "triage"
    And "gemma" needs 5 sequences for "customer" and "judge"
    And the server settings are 5 parallel sequences and 2 loaded models

  Scenario: B124.5 An option replaces the agent's routes in the plan
    Given a models file whose "local_fast" profile runs the agent on "qwen" and the customer and judges on "gemma"
    And an option "e2b-none" on the model "e2b"
    When the serving plan of "local_fast" with the option "e2b-none" is computed
    Then "e2b" needs 2 sequences for "resolve" and "triage"
    And no sequence is planned on "qwen"

  Scenario: B122.16 A simulator replaces the customer's route in the plan
    Given a models file whose "local_fast" profile runs the agent on "qwen" and the customer and judges on "gemma"
    And the "ollama" backend runs 4 episodes at once
    And a simulator "qwen4b" on the model "qwen"
    When the serving plan of "local_fast" with the simulator "qwen4b" is computed
    Then "qwen" needs 9 sequences for "resolve", "triage" and "customer"
    And "gemma" needs 1 sequences for "judge"

  Scenario: B124.5 One model for every role needs a sequence per repeated role and one spare
    Given a models file whose "local_smoke" profile runs every role on "qwen2b"
    When the serving plan of "local_smoke" is computed
    Then "qwen2b" needs 3 sequences for "resolve", "customer", "triage" and "judge"
    And the server settings are 3 parallel sequences and 1 loaded models

  Scenario: B124.12 Two local servers on one port are refused
    Given two openai_compatible backends whose servers both declare port 8081
    When the models file is parsed
    Then it is refused naming "port 8081"

  Scenario: B124.12 Weights and a port belong to an openai_compatible server only
    Given an ollama backend whose server declares weights
    When the models file is parsed
    Then it is refused naming "weights"

  Scenario: B124.11 The reference workspace's local profiles hold their plans
    Given the reference workspace
    Then every local profile and option declares server slots that hold its plan

  Scenario: B124.11 The workstation profile runs on llama-server, one process per model
    Given the reference workspace
    Then the "workstation" profile and its options reach only openai_compatible backends that declare weights and a port
    And its options are "qwen2b-none", "qwen4b-none", "qwen9b-none", "qwen35b-none" and "qwen122b-none"

  # Design note 124, amendment 21 and 22 Oct 2026: vLLM servers, the concurrent plan and the
  # memory split.

  Scenario Outline: B124.14 A vLLM server declares what its command needs, and nothing it does not
    Given a vLLM server declaring <declared>
    When the models file is parsed
    Then it is refused naming "<field>"

    Examples:
      | declared                                                     | field       |
      | weights, port and family but no weights_gib                  | weights_gib |
      | weights, port and weights_gib but no family                  | family      |
      | weights, weights_gib and family but no port                  | port        |
      | weights, port, weights_gib, family and parallel 9            | parallel    |
      | weights, port, weights_gib, family and loaded 2              | loaded      |

  Scenario Outline: B124.14 A llama server declares no vLLM field and keeps its slots
    Given a llama server declaring <declared>
    When the models file is parsed
    Then it is refused naming "<field>"

    Examples:
      | declared                       | field        |
      | parallel 9, loaded 1, family   | family       |
      | parallel 9, loaded 1, alone    | alone        |
      | loaded 1 but no parallel       | parallel     |

  Scenario: B124.22 A server two arms call carries both arms' sequences, plus one spare
    Given a models file on vLLM servers: the agent on "ws_a", the customer and judges on "ws_c", an option "opt-b" on "ws_b", each paced at 16 slots
    When the concurrent plan of the profile's own routes and the option "opt-b" is computed
    Then "ws_c" needs 33 sequences
    And "ws_a" needs 17 sequences and "ws_b" 17

  Scenario: B124.22 One arm's episodes are split between the pool's members, never doubled
    Given a models file on vLLM servers: the agent on "ws_a", the customer and judges on "ws_c", an option "opt-b" on "ws_b", each paced at 16 slots
    And a simulator "m-a" on "ws_a" and a simulator "m-c" on "ws_c"
    When the concurrent plan of the profile's own routes with the simulators "m-a" and "m-c" is computed
    Then "ws_a" needs 33 sequences
    And "ws_c" needs 17 sequences

  Scenario: B124.15 Weights that leave less than 1 GiB of cache per server are refused
    Given a models file on vLLM servers: the agent on "ws_a", the customer and judges on "ws_c", an option "opt-b" on "ws_b", each paced at 16 slots
    And the servers' weights are 40, 40 and 23 GiB
    When the memory of the concurrent plan of the profile's own routes and the option "opt-b" is split
    Then it is refused naming "ws_a", "ws_b" and "ws_c"

  Scenario: B124.15 A server marked alone is not planned with other arms
    Given a models file on vLLM servers: the agent on "ws_a", the customer and judges on "ws_c", an option "opt-b" on "ws_b", each paced at 16 slots
    And "ws_b" runs alone
    When the concurrent plan of the profile's own routes and the option "opt-b" is computed
    Then the plan is refused naming "ws_b" and "alone"
    When the concurrent plan of the option "opt-b" alone is computed
    Then "ws_b" needs 17 sequences

  Scenario: B124.15 A vLLM server serves one model
    Given a models file on vLLM servers: the agent on "ws_a", the customer and judges on "ws_c", an option "opt-b" on "ws_b", each paced at 16 slots
    And an option "opt-a2" on "ws_a" with another model
    When the concurrent plan of the profile's own routes and the option "opt-a2" is computed
    Then the plan is refused naming "ws_a", "model-a" and "model-a2"

  Scenario: B124.23 Each server gets its weights, its overhead and the rest of the budget by its need
    Given a models file on vLLM servers: the agent on "ws_a", the customer and judges on "ws_c", an option "opt-b" on "ws_b", each paced at 16 slots
    And the servers' weights are 9, 4.5 and 16 GiB
    When the memory of the concurrent plan of the profile's own routes and the option "opt-b" is split
    Then "ws_c" gets 16 GiB of weights, 4 GiB of overhead and 33 / 67 of 62.5 GiB of cache
    And the shares sum to at most 104 GiB
    And every utilisation is its share / 119.7 rounded down to 0.01

  Scenario Outline: B124.20 Reasoning on a vLLM route is bounded, and a budget goes only where it is sent
    Given a models file on vLLM servers: the agent on "ws_a", the customer and judges on "ws_c", an option "opt-b" on "ws_b", each paced at 16 slots
    And the option "opt-b" with reasoning <effort> and <budget>
    When the models file is parsed
    Then the parse is refused naming "opt-b" and "thinking_budget"

    Examples:
      | effort | budget              |
      | low    | no thinking budget  |
      | unset  | no thinking budget  |
      | none   | a budget of 512     |

  Scenario: B124.20 A thinking budget on a server that is not vLLM is refused
    Given a models file whose "local_fast" profile runs the agent on "qwen" and the customer and judges on "gemma"
    And an option "qwen-low" on the model "qwen" with reasoning low and a budget of 512
    When the models file is parsed
    Then the parse is refused naming "qwen-low" and "thinking_budget"

  # Amended by note 130 §3 and §8: the learners', the designer's and the agents' reasoning effort aside.
  Scenario: B124.19 workstation_fast is local_fast on the workstation's vLLM servers
    Given the reference workspace
    Then "workstation_fast" has the routes, options and simulators of "local_fast", each on a vLLM server
    And every "-low" option of "workstation_fast" bounds its thinking at 512 tokens
    And every plan of "workstation_fast" holds, and its whole profile's servers fit the budget together
