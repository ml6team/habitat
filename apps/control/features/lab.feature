Feature: The layer experiment's runner spends its budget, stops, resumes and reports
  The runner plays the baseline on a validation panel, then steps one layer at a time,
  promoting what the panel shows is worth it, until every layer has stopped or the budget is
  spent. It runs on the synthetic world offline and in seconds, and on the services through
  the stack executor. Design note 098.

  Scenario: B098.2 No step starts unless its estimate fits the budget
    Given the layers spec "layers-retail" with a budget of 6 euros
    When it runs on the synthetic world with seeds 0 to 4
    Then every step started only when the spend before it plus its estimate fitted the cap

  Scenario: B098.3 A run's spend stays within its cap, give or take its last step
    Given the layers spec "layers-retail" with a budget of 10 euros
    When it runs on the synthetic world with seeds 0 to 4
    Then each run's spend is at most its cap plus the last step's overrun

  Scenario: B098.2 A budget that cannot measure every layer once is refused before any spend
    Given the layers spec "layers-retail" with a budget of 3 euros
    When it runs on the synthetic world with seed 0
    Then the run is refused naming what measuring every layer once needs
    And no step was recorded

  Scenario: B098.9 A run in which no layer learns stops early and measures nothing
    Given the layers spec "layers-retail" with a budget of 10 euros
    And a synthetic world in which no layer's candidates change success
    When it runs on the synthetic world with seed 3
    Then nothing was promoted and no sealed measurement ran
    And the run stopped as "no_learning" saying what was left unspent

  Scenario: B098.15 The runner spends more on the layer that learns
    Given the layers spec "layers-retail" with a budget of 20 euros
    And a synthetic world in which only the harness's candidates gain, strongly
    When it runs on the synthetic world with seeds 0 to 5
    Then over the runs the harness took more steps than any other layer
    And the other layers stopped as "no_learning", "patience", "exhausted" or "unaffordable"

  Scenario: B098.16 An interrupted run resumes after its last recorded step
    Given the layers spec "layers-retail" with a budget of 10 euros
    When it runs on the synthetic world with seed 1, interrupted during its third step
    And it runs again on the same run
    Then the plan and the baseline were recorded once
    And the steps are numbered without a gap or a repeat
    And the run finished with its scorecard

  Scenario: B098.11 The scorecard's files are written beside the run
    Given the layers spec "layers-retail" with a budget of 10 euros
    When it runs through the command line on the synthetic world with seed 2
    Then the run's folder holds report.md and report.json
    And report.md says "Synthetic world: never for the post"

  Scenario: B098.4 A promotion inside a layer run never reaches the workspace's agents
    Given the workspace run in which "gus" has the seed context active
    And a context learner that proposes better instructions
    When a layer run with the prompt layer runs on the services
    Then the prompt layer was promoted by an autonomous decision in the layer run
    And the workspace run's log is unchanged

  Scenario: B098.10 A configuration played on the panel is not played again
    Given a context learner that proposes better instructions
    When a layer run with the prompt layer runs on the services
    And the layer run is played again on the services
    Then no panel episode ran twice for one configuration
