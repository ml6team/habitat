Feature: The proof run over the services
  The layer comparison as the proof run needs it (design note 145, part 1): its prompt round
  written by the lab runner model, its budgets metered in hosted-equivalent euros on a profile
  whose models carry no price, a calibration ladder before registration, and a report that
  says how the run ended. The services are fakes or the synthetic world; no model is called.

  Scenario: B145.2 The plan refuses a lab runner the profile does not declare, naming those it declares
    Given a comparison spec on the "workstation_fast" profile naming the lab runner "codex"
    When its plan is asked for
    Then the plan is refused at "lab_runner" naming "anthropic, claude-code"
    And nothing was played or recorded

  Scenario: B145.2 Every learner call of the prompt layer's round goes to the lab runner's route
    Given a comparison on the fakes whose spec names the lab runner "scripted" the profile declares
    When the run optimises its prompt layer with a scripted learner
    Then the round's learner was given the route "reflect.gepa@scripted"
    And the run recorded the prompt layer's start with the lab runner "scripted" before its candidate was frozen
    And no episode's agent or customer was routed to a lab runner

  Scenario: B145.2 Without a lab runner the round calls the profile's own learner route
    Given a comparison on the fakes whose spec names no lab runner
    When the run optimises its prompt layer with a scripted learner
    Then the round's learner was given the route "reflect.gepa"
    And the run recorded the prompt layer's start with no lab runner

  Scenario: B145.1 The plan refuses an unpriced profile without a cost axis, naming the field
    Given a comparison spec on the "workstation" profile without a cost axis
    When its plan is asked for
    Then the plan is refused at "cost_axis" naming "tokens_priced_as_hosted"
    And nothing was played or recorded

  Scenario: B145.1 On the cost axis the plan says the budgets are in hosted-equivalent euros
    Given a comparison spec on the "workstation" profile on the cost axis "tokens_priced_as_hosted"
    When its plan is asked for
    Then the plan says the budgets are metered in hosted-equivalent euros and that nothing is paid
    And the plan names "qwen3.5-35b-a3b as gemini-3.5-flash-lite"

  Scenario: B145.1 On the cost axis an unpriced profile's run is metered in hosted-equivalent euros
    Given a comparison on the fakes on the "workstation" profile on the cost axis "tokens_priced_as_hosted"
    When the run optimises its prompt layer with a scripted learner
    Then the prompt layer's spend on the meter is its episodes' and its learner's tokens at their hosted equivalents' prices
    And the block's spend on the meter is its episodes' tokens at the hosted equivalent's price
    And no episode of the run carries a cost of its own

  Scenario: B145.1 A harness lab runner's tokens are counted on its layer and charged nothing
    Given a comparison on the fakes on the "workstation" profile on the cost axis "tokens_priced_as_hosted", its lab runner "claude-code"
    When the run optimises its prompt layer with a scripted learner
    Then the round's learner was given the route "reflect.gepa@claude-code"
    And the prompt layer's spend on the meter is its episodes' tokens alone at the hosted equivalent's price
    And the layer records the lab runner's tokens as tokens without a price
    And the report says the change was written by the lab runner "claude-code" and its tokens were not charged

  Scenario: B145.1 On the cost axis a frontier episode's own cost is none, whether or not the usage stream holds its calls
    Given an episode played on the "workstation" profile on the cost axis, its agent calls on the usage stream
    When the model frontier reads the episode's own cost from the run's meter
    Then the episode's own cost is none, as its archive has it
    And the meter counts the same calls at the hosted equivalent's price

  Scenario: B145.4 A pair records whether its task's gold makes a write, as the grader reports it
    Given a comparison on the fakes whose grader says the gold of even-numbered tasks makes no write
    When the run optimises its prompt layer with a scripted learner
    Then each pair of the block says whether its task's gold makes a write
    And the report gives both arms' pass rates on write-required tasks and on the others apart
    And the report gives both arms' seconds and tokens per resolved task

  Scenario: B145.6 Of the seeds a spec declares, a command without a seed acts on the first
    Given a comparison spec on the synthetic world that declares the seeds 3, 4 and 5
    When it is simulated without a seed
    Then the run of seed 3 is registered and no other

  Scenario: B145.6 A seed the spec does not declare is refused, naming those it declares
    Given a comparison spec on the synthetic world that declares the seeds 3, 4 and 5
    When it is simulated with the seed 9
    Then it is refused naming the seeds "3, 4, 5"
    And no run of the experiment exists

  Scenario: B145.6 A submission runs one seed, the first whose run has not claimed yet
    Given a comparison spec on the synthetic world that declares the seeds 3, 4 and 5
    And the run of seed 3 has claimed
    When the experiment is submitted
    Then one job is submitted, for seed 4

  Scenario: B145.6 The prompt round learns and selects on the comparison's department alone
    Given a comparison on the fakes in "retail" for "ava", who also holds the badge of "airline"
    When the run optimises its prompt layer with a scripted learner
    Then the round's train and selection tasks are all of "retail"
    And the round's episodes were all played in "retail"

  Scenario: B145.6 The gate takes the frozen candidate in the comparison's own run, against the frozen baseline
    Given a comparison on the fakes whose spec names no lab runner
    When the run optimises its prompt layer with a scripted learner
    And the gate is asked for the agent's newest context candidate in the comparison's run
    Then the gate decided between the frozen candidate and the frozen baseline's context
    And its decision is recorded in the comparison's run

  Scenario: B145.4 A block's start is recorded before its first episode
    Given a comparison on the fakes whose spec names no lab runner
    When the run optimises its prompt layer with a scripted learner
    Then the run recorded the start of block 1 of 1, its 5 tasks and the prompt layer, before the block's first episode

  Scenario: B145.6 The report without a seed gives every declared seed's ending, and "k of 3 graduated" comes out of it
    Given a comparison spec on the synthetic world that declares the seeds 3, 4 and 5
    And the runs of seeds 4 and 5 have finished on the synthetic world
    When its report is asked for without a seed
    Then the report's first line says how many of the 3 declared seeds graduated, per layer
    And it gives one ending line per declared seed, seed 3 as not run
    And it says the full report of seed 5 follows and how to ask for another's

  Scenario: B145.6 The plan of a comparison on the customer pool its lineage is measured on is not refused
    Given a comparison on the fakes whose lineage and spec name the crossed pool "alpha" and "beta", its condition measured
    When its plan is asked for
    Then the plan gives the registration digest and no refusal
