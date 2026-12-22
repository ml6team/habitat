Feature: A learning loop per agent over the environment's processes
  The baseline condition runs every scenario once; each loop ranks the agents on the latest
  run of the processes, takes the top open agent, and changes it at the models (its first
  loop only), context, harness and environment steps in order, each intervention measured by
  its screen and adopted when positive before the next step; when anything was adopted every
  scenario runs again, a suspected break is settled by asks, and a spec with `checkpoint:
  true` plays the evaluation layout every fourth loop. Design note 143 as note 144 amends it,
  on the synthetic world.

  Scenario: B143.11 (amended by B144.17, 27 Oct) Loops that adopt nothing go on, each taking another open agent
    Given a chain of loops over the scenarios where nothing any agent tries helps
    When it runs 4 loops on the synthetic world
    Then loops 1 to 4 took four agents and adopted nothing, and no loop records that the chain stops

  Scenario: B143.9 A loop starts from the baseline condition's run of every scenario, copied into its run
    Given a chain of loops over the scenarios
    When it runs 1 loop on the synthetic world
    Then loop 1's start is a run of every scenario once, three journeys and seven visits, copied from the baseline condition's run
    And each failed visit names the agent whose decision failed and its kind

  Scenario: B143.12 (amended by B144.4, B144.30) A loop steps through models, context, harness and environment for its agent, adopting before the next step
    Given a chain of loops over the scenarios where a context change for Jun helps a lot
    When it runs 1 loop on the synthetic world
    Then loop 1 takes Jun, the Shop, and its steps are models, context, harness and environment in that order
    And the context step is adopted and the harness step starts from it
    And only a shortlist of 2 of the spec's model options was screened for Jun
    And the loop's name reads "Learning loop 1: Jun, the Shop"

  Scenario: B143.29 A loop's plan records the chain's length, the screen's asks and the checkpoint's period
    Given a chain of loops over the scenarios
    When it runs 2 loops on the synthetic world
    Then loop 1's plan records 2 loops, 10 asks per arm and a checkpoint every 4th loop
    And its screening label counts "1 failure point" in the singular

  Scenario: B143.14 After an adoption every scenario runs again, and a break withdraws the change that lost there
    Given a chain of loops over the scenarios where a context change for Dev fixes its failure but breaks travel abroad
    When it runs 1 loop on the synthetic world
    Then the run after it fails travel abroad at Dev, a journey that passed in the start
    And the break's asks withdrew the context step, and the run was repeated without it
    And the configuration in effect after the loop is its start's
    And the loop's finding names the withdrawn intervention by its number from 1

  Scenario: B143.15 The run after an adoption checks the screen's predictions
    Given a chain of loops over the scenarios where a context change for Jun helps a lot
    When it runs 1 loop on the synthetic world
    Then the run after it checks each failure point the context step won against its visit
    And the loop's finding gives the steps' counts and the journeys before and after

  Scenario: B143.16 Loops continue past one pass, an agent that is fixed dropping down
    Given a chain of loops over the scenarios where a context change for Jun helps a lot
    When it runs 2 loops on the synthetic world
    Then loop 2 does not take Jun and starts from the run of the processes loop 1 ended on

  Scenario: B143.18 With checkpoint true, every fourth loop plays the evaluation layout once, which no ranking reads
    Given a chain of loops over the scenarios where every agent's context change helps a lot
    When it runs 4 loops on the synthetic world
    Then loop 4 records a checkpoint on the evaluation layout and loops 1 to 3 none
    And loop 4's ranking reads its start, not the checkpoint
