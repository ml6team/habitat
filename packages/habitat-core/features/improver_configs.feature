Feature: Improver configs are artefacts on the registry's improver layer
  Each improver kind has a typed config whose seed is today's hard-coded default; configs are
  content-addressed, one active per kind, and the envelope and the constitution's budgets
  bound what a config may change. Design note 048.

  Scenario: B048.1 A config of another kind is outside the envelope
    Given the default envelope and no caps
    And the seed "gepa" config as the incumbent
    When the seed "optimize_anything" config is checked as its candidate
    Then the envelope names "optimize_anything"
    And the envelope names "gepa"

  Scenario: B048.2 An envelope that freezes improver configs refuses every change
    Given an envelope whose improvers may change nothing
    And the seed "gepa" config as the incumbent
    When a "gepa" candidate with minibatch 5 is checked
    Then the envelope names "configs"

  Scenario: B048.3 A meta config whose round would exceed the cap is outside the envelope
    Given the default envelope and a cap of 120 episodes per "meta" round
    And the seed "meta" config as the incumbent
    When a "meta" candidate with budget 20 and probe episodes 10 is checked
    Then the envelope names "cap of 120"

  Scenario: B048.3 An environment search config over its cap is outside the envelope
    Given the default envelope and a cap of 32 episodes per "envsearch" round
    And the seed "envsearch" config as the incumbent
    When an "envsearch" candidate with 40 rollouts is checked
    Then the envelope names "cap of 32"

  Scenario: B048.3 A config within the caps is inside the envelope
    Given the default envelope and a cap of 120 episodes per "meta" round
    And the seed "meta" config as the incumbent
    When a "meta" candidate with budget 8 and probe episodes 12 is checked
    Then the envelope names nothing

  Scenario: B048.5 An improver-layer event whose agent is not an improver kind is reported
    Given a run with the seed "gepa" config promoted on the improver layer
    When a candidate is proposed on the improver layer for the agent "ava"
    Then the log check reports "unknown_improver"

  Scenario: B048.5 Improver configs seed, propose and promote under the log's rules
    Given a run with the seed "gepa" config promoted on the improver layer
    When a "gepa" candidate with minibatch 5 is proposed by "meta" and promoted without a gate
    Then the log check reports "promotion_without_gate"

  Scenario Outline: B048.6 Each kind's seed is today's hard-coded default
    When the seed "<kind>" config is built
    Then it equals today's defaults for "<kind>"

    Examples:
      | kind              |
      | gepa              |
      | optimize_anything |
      | envsearch         |

  Scenario Outline: B121.10 A log that promoted a config of a kind note 121 retired still checks clean
    Given a run in which a "<kind>" config was promoted on the improver layer before note 121
    When the log is checked
    Then it reports no problem

    Examples:
      | kind       |
      | reflection |
      | sft        |
      | scheduler  |

  Scenario: B048.7 Config ids are content addresses with a level per kind
    When the ids of two equal "gepa" configs are computed
    Then they are equal
    And a "gepa" config with minibatch 5 has another id
    And a "gepa" config is level 1 and a "meta" config is level 2

  Scenario: B048.7 A config's text parses back to the same config, and other kinds are refused
    When the seed "optimize_anything" config is written as text and parsed
    Then it is the same config
    And parsing it as a "gepa" config names "optimize_anything"
    And parsing "{\"kind\": \"gepa\", \"minibach\": 4}" as a "gepa" config names "minibach"

  Scenario: B048.3 A scaled budget never exceeds the budget asked
    Then a share of 1.0 of 24 episodes is 24
    And a share of 0.3 of 10 episodes is 3
    And a share of 0.05 of 10 episodes is 1

  Scenario: B048.14 Logs written before Phase 7 still verify
    Given the logs recorded before Phase 7
    When they are loaded
    Then every hash verifies
