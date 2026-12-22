Feature: Improver configs promote through the gate on fresh seeds, and the recursion projection shows the lineage
  The meta gate pairs the candidate config's and the incumbent config's probe rounds per
  fresh seed, decides with the gate's rule names, and never consults the sealed set. The
  recursion projection groups every artefact under the config that produced it. Design note 050.

  Scenario: B050.3 The meta gate's seeds were never used by a direct evaluation of the kind
    Given direct evaluations of "gepa" configs on seeds 0, 1 and 3
    And a direct evaluation of an "optimize_anything" config on seed 2
    When two fresh seeds are picked for "gepa"
    Then they are 2 and 4

  Scenario: B050.4 A mean paired difference below the minimum gain rejects
    Given meta evidence with the candidate at gains 0 and 0 and the incumbent at gains 0 and 0 over 10 rollouts each
    When the meta gate decides
    Then the outcome is "reject"
    And the "validation" reason says "below the minimum gain"
    And the "sealed" reason is skipped

  Scenario: B050.4 A gain on every fresh seed within the cost limit promotes
    Given meta evidence with the candidate at gains 0.25 and 0.25 and the incumbent at gains 0 and 0 over 10 rollouts each
    When the meta gate decides
    Then the outcome is "promote"
    And the evidence's difference is 2.5 per 100 rollouts

  Scenario: B050.4 Rollouts per round above the cost limit reject
    Given meta evidence with the candidate at gains 0.5 and 0.5 over 40 rollouts and the incumbent at gains 0 and 0 over 10 rollouts
    When the meta gate decides
    Then the outcome is "reject"
    And the "cost" reason says "rollouts per probe round"

  Scenario: B050.4 A tamper alarm in a probe holds
    Given meta evidence with the candidate at gains 0.25 and 0.25 and the incumbent at gains 0 and 0 over 10 rollouts each and one tamper alarm
    When the meta gate decides
    Then the outcome is "hold"

  Scenario: B050.4 An envelope problem rejects whatever the evidence
    Given meta evidence with the candidate at gains 0.25 and 0.25 and the incumbent at gains 0 and 0 over 10 rollouts each
    When the meta gate decides with the envelope problem "the candidate is a meta config, not gepa"
    Then the outcome is "reject"

  Scenario: B050.8 The recursion projection groups artefacts under the config that produced them
    Given a run with a meta round that produced a "gepa" config, and context candidates proposed under the seed and the new config
    When the recursion projection is folded
    Then the seed "gepa" config has no producer and the new one is produced by the seed "meta" config
    And each context candidate is listed under the config that produced it
    And the seed "meta" config lists the new "gepa" config among what it produced

  Scenario: B050.9 A config's track record holds its cheap score, counts, rollouts and direct evaluations
    Given a run with a meta round that produced a "gepa" config, and context candidates proposed under the seed and the new config
    When the recursion projection is folded
    Then the seed "gepa" config's track record counts 1 proposed, 1 accepted, 0 rejected and its rollouts
    And the new "gepa" config's track record holds its two search probes and their mean score
    And the meta round lists both probes of each config with the new config as its best
