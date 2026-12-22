Feature: The configuration frontier's report is per agent, by model and reasoning level
  The experiment once, an overview row per agent, then one section per agent: its arms by
  model, reasoning level and plain or tuned, the frontier chart, what tuning bought, the
  interaction, substitution claims and the tuned artefacts. Nothing is pooled across agents.
  Design note 123 §6.

  Scenario: B123.8 One section per agent, arms named by model and reasoning level
    Given a finished configuration frontier with agents "gus" and "ben"
    When its report is built
    Then it has an overview row for "gus" and one for "ben"
    And it has a section "Agent `gus`" and a section "Agent `ben`"
    And every arm is named by its model and reasoning level, plain or tuned, never by an option
    And it holds one SVG chart per agent

  Scenario: B123.11 A dev run says it is not a result
    Given a finished configuration frontier with agents "gus" marked as a dev run
    When its report is built
    Then it says "Dev run: not a result"

  Scenario: B122.18 A crossed frontier's report shows success per member and labels sensitive effects
    Given a finished configuration frontier for "gus" on the crossed pool "e4b" and "qwen4b" whose first arm's tuning wins every task on "e4b" and loses every task on "qwen4b"
    When its report is built
    Then it shows each configuration's success on "e4b" and on "qwen4b"
    And the first arm's tuning gain is labelled simulator-sensitive
