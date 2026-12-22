Feature: Note 098's runner estimates what it plays and says it is exploratory
  A step's estimate counts every episode the step plays: a round's allowance, which is now a
  hard limit, and the environment search's baseline rollouts beside its own. Every report the
  runner writes says that its gains are not findings, and no document calls them unbiased.
  Pure functions and the repository's documents. Design note 102.

  Scenario: B102.16 Every report says the runner is exploratory
    Given a finished layers run on the synthetic world
    When its report is rendered as markdown and as JSON
    Then both carry the exploratory line
    And neither calls a gain unbiased

  Scenario: B102.16 A campaign report and a plan say it too
    Given two finished layers runs of a campaign on the synthetic world
    When the campaign report and a run's plan are rendered
    Then both carry the exploratory line

  Scenario: B102.16 No document calls a first-step gain unbiased
    When the README is read
    Then it calls no first-step gain unbiased

  Scenario: B102.15 An environment step's estimate counts the search's baselines
    Given a layers spec whose environment layer searches 2 targets with 3 rollouts and k of 1, then runs a round of 10 episodes
    When the environment step is estimated with a panel of 10
    Then the estimate counts 2 × (1 + 3) + 10 + 10 = 28 episodes

  Scenario: B102.15 A round step's estimate is its allowance and its panel
    Given a layers spec whose prompt layer runs a round of 10 episodes
    When the prompt step is estimated with a panel of 10
    Then the estimate counts 20 episodes and one round's reflection
