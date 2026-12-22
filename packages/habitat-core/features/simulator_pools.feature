Feature: Customer simulators crossed across episodes and paired across arms
  A profile declares a pool of customer simulators; an experiment or comparison names its pool
  and mode. In crossed mode each episode's simulator is drawn from the registration, the task
  and the repeat, never the arm, balanced within each department and block; in fixed mode a
  pool of one plays every episode. Claims report their effect per simulator. Design note 122.

  Scenario: B122.1 A pool member the profile does not declare is refused
    Given the profile "local_fast" declares the simulators "e4b" and "qwen2b"
    And a comparison spec whose customer pool is "e4b" and "gpt"
    When it is loaded
    Then it is refused naming "customers.pool"

  Scenario: B122.1 An unknown mode is refused
    Given the profile "local_fast" declares the simulators "e4b" and "qwen2b"
    And a comparison spec whose customer pool is "e4b" and "qwen2b" in mode "random"
    When it is loaded
    Then it is refused naming "customers.mode"

  Scenario: B122.2 A resumed run whose pool changed is refused
    Given a crossed comparison registered with the pool "e4b" and "qwen2b"
    When it resumes with the pool "e4b" alone
    Then it refuses and asks for a new run

  Scenario: B122.2 Both arms of a pair meet the same simulator
    Given a crossed comparison registered with the pool "e4b" and "qwen2b"
    When the draw is computed for every task and repeat, once per arm
    Then each pair's two episodes have the same simulator
    And every draw equals the draw recorded in the registration

  Scenario: B122.3 The pool is balanced within a department and block
    Given a crossed pool of 2 members and a block of 9 retail tasks
    When the block is drawn
    Then each member plays 4 or 5 pairs in retail

  # B122.4's runtime halves are checked where they run: the session and its record in
  # apps/env (customer_usage.feature), the episode's member and route in apps/control
  # (simulator_pools.feature); the gateway's route is below.

  Scenario: B122.5 A claim whose sign differs between simulators is simulator-sensitive
    Given a crossed comparison whose candidate gains 10 points with "e4b" and loses 4 with "qwen2b"
    When the report is built
    Then it shows the effect per simulator
    And the claim is labelled simulator-sensitive

  # Added while building part 2 ("Part 2 as built"): the manifest, the spec's sizes, the
  # draw's rotation and the gateway's routes.
  Scenario: B122.12 Simulators for an undeclared profile are refused
    Given simulators declared for the profile "nowhere"
    When the models manifest is loaded
    Then it is refused naming "nowhere"

  Scenario: B122.12 A simulator on an undeclared backend is refused
    Given a simulator "lost" of "local_fast" on the backend "vllm"
    When the models manifest is loaded
    Then it is refused naming "lost" and "vllm"

  Scenario: B122.13 A fixed pool of two members is refused
    Given customers with the pool "e4b" and "qwen4b" in mode "fixed"
    When the customers are read
    Then they are refused naming "fixed" and "one"

  Scenario: B122.13 A crossed pool of one member is refused
    Given customers with the pool "e4b" in mode "crossed"
    When the customers are read
    Then they are refused naming "crossed" and "two"

  Scenario: B122.2 The draw depends on the seed, the pool and the task order, never the arm
    Given customers with the pool "e4b" and "qwen4b" in mode "crossed"
    And the registered order of retail's 12 tasks
    When the draw is computed twice with seed 3
    Then both draws are equal and give each task one member of the pool
    And the draw's digest changes when the pool changes
    And repeat 1 gives every task the other member than repeat 0

  Scenario Outline: B122.3 Every contiguous block of a department is balanced
    Given a crossed pool of <members> members
    And the registered order of retail's <tasks> tasks
    When the draw is computed with seed <seed>
    Then every contiguous block of <block> tasks gives each member between the floor and the ceiling of its share

    Examples:
      | members | tasks | block | seed |
      | 2       | 15    | 5     | 0    |
      | 3       | 15    | 5     | 1    |
      | 3       | 20    | 4     | 7    |
      | 4       | 9     | 3     | 2    |

  Scenario: B122.4 The gateway serves each simulator for every customer role under the role's key
    Given a workspace whose profile "local_fast" declares the simulators "e4b" and "qwen4b"
    When the gateway plan is made for "local_fast"
    Then it routes "customer.retail@e4b" to the model "gemma4:e4b-16k"
    And the key of "customer.retail" may call "customer.retail@e4b" and "customer.retail@qwen4b"
    And no agent key may call a simulator route

  Scenario: B122.19 Effects of opposite sign between two members are simulator-sensitive
    Given the member "e4b" with 8 wins and 0 losses over 10 pairs and "qwen4b" with 0 wins and 6 losses over 10 pairs
    When the sensitivity is tested
    Then the effect is 0.8 on "e4b" and -0.6 on "qwen4b"
    And it is simulator-sensitive by Fisher's exact test with p below 0.1

  Scenario: B122.19 Homogeneous members are not simulator-sensitive
    Given the member "e4b" with 5 wins and 2 losses over 10 pairs and "qwen4b" with 6 wins and 2 losses over 10 pairs and "gemma26b" with 4 wins and 2 losses over 10 pairs
    When the sensitivity is tested
    Then it is not simulator-sensitive, by the chi-square test with p above 0.1

  Scenario: B122.19 Fewer than two members with discordant pairs give p of 1
    Given the member "e4b" with 3 wins and 0 losses over 10 pairs and "qwen4b" with 0 wins and 0 losses over 10 pairs
    When the sensitivity is tested
    Then it is not simulator-sensitive, with p of 1

  Scenario: B122.14 A pooled lineage with fewer repeats than members is refused
    Given condition settings whose lineage "retail" has the crossed pool "e4b" and "qwen4b" and 1 repeat
    When the condition settings are read
    Then they are refused naming "repeats"

  Scenario: B122.14 A pooled lineage's condition is keyed by its pool and its repeats meet the members in turn
    Given condition settings whose lineage "retail" has the crossed pool "e4b" and "qwen4b" and 2 repeat
    When the condition settings are read
    Then the condition's id differs from the same lineage's without the pool
    And repeat 0 plays on "e4b" and repeat 1 on "qwen4b"

  Scenario: B122.14 A comparison whose pool differs from its baseline lineage's is refused
    Given a comparison spec whose customer pool is "e4b" and "qwen4b"
    And its baseline lineage measures the pool "e4b" alone
    When it is registered
    Then the registration is refused naming "customers"

  Scenario: B122.15 A crossed candidate is paired with the condition's repeat on its drawn member
    Given a crossed comparison registered with the pool "e4b" and "qwen4b"
    When each held-out task's pairing is asked for
    Then a task drawn to "e4b" plays with seed 0 and pairs with repeat 0
    And a task drawn to "qwen4b" plays with seed 1 and pairs with repeat 1
