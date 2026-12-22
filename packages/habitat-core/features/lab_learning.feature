Feature: Layer runs that learn
  A layer experiment's model layer tries its options until they run out, an unpriced run
  weighs time to resolution as its cost, the spec names what a round searches and the band its
  environment keeps, the environment step targets tasks outside the band, frontier adoption
  keeps only the largest outward move on the Pareto frontier of pass rate against cost, and a
  chained iteration decides what to take from the one before it. Design note 131.

  Scenario Outline: B131.1 A spec naming what no round can search is refused
    Given a layers spec for gus on retail with a prompt, a harness and an environment layer
    And <flaw>
    When the spec is loaded
    Then it is refused naming "<field>"

    Examples:
      | flaw                                          | field  |
      | prompt components [resolve, memory]           | layers |
      | prompt components [resolve, resolve]          | layers |
      | harness components [bundle]                   | layers |
      | harness components [settings, settings]       | layers |
      | an environment band of [0.7, 0.3]             | layers.environment |

  Scenario: B131.3 A spec without the new fields keeps its digest and plans as before
    Given a layers spec for gus on retail with a prompt, a harness and an environment layer
    When the spec is loaded
    Then its dump names no chain, components, band, adoption or carry
    And a layer's posterior starts from the policy's prior

  Scenario Outline: B131.4 The model layer stops only when its options run out
    Given the model layer with <history>
    When its stop is decided
    Then the model layer <verdict>

    Examples:
      | history                                          | verdict                    |
      | two steps without a promotion, no regression     | does not stop              |
      | one step that regressed by 30 points             | does not stop              |
      | one step and no option left                      | stops as "exhausted"       |
      | four steps, the last one promoted                | stops as "max_steps"       |

  Scenario: B131.5 An unpriced comparison weighs seconds where a priced one weighs dollars
    Given an unpriced candidate that passes 5 of 10 panel items where the incumbent passes 5, in half the seconds per episode
    When the step is decided
    Then the outcome is "promoted_efficiency"
    And a reason names "seconds per episode"

  Scenario: B131.5 An unpriced gain that takes too long per resolved task is not promoted
    Given an unpriced candidate that passes 8 of 10 panel items where the incumbent passes 4, in 3 times the seconds per episode
    When the step is decided
    Then the outcome is "no_gain"
    And a reason names "seconds per resolved task"

  Scenario: B131.6 An unpriced run's scorecard names time to resolution as its cost axis
    Given a finished unpriced layers run
    When its scorecard is printed
    Then it says "Cost axis: time to resolution"

  Scenario: B131.7 A round searches the named components that run, in the spec's order
    Then the components named resolve, triage, playbook of playbook, exemplars, resolve, tool_guides, triage are resolve, triage, playbook
    And the components named resolve, triage of playbook, exemplars, resolve, tool_guides leave out triage
    And the components named nothing of playbook, exemplars, resolve are playbook, exemplars, resolve

  Scenario: B131.9 Environment targets come from tasks outside the band first
    Given train tasks a to h, of which the incumbent passed a 0 of 4, b 1 of 4, c 4 of 4 and d 2 of 4
    When three targets are chosen in the band 0.3 to 0.7
    Then the targets begin with a, b
    And the third target has no evidence
    And choosing again with the same seed gives the same targets

  Scenario Outline: B131.10 The relative frontier gain
    Then a candidate at <q_c> against <q_i> at cost ratio <cost> has a relative frontier gain of <gain>

    Examples:
      | q_c | q_i | cost | gain |
      | 0.5 | 0.5 | 1.0  | 0.0  |
      | 0.4 | 0.5 | 1.2  | 0.0  |
      | 0.6 | 0.5 | 1.0  | 0.2  |
      | 0.5 | 0.5 | 0.5  | 0.5  |
      | 0.5 | 0.5 | 2.0  | 0.0  |

  Scenario: B131.11 A promotion that is dominated on the frontier is no gain
    Given an unpriced candidate that passes 5 of 10 panel items where the incumbent passes 5, in half the seconds per episode and twice the tokens
    When the step is decided under frontier adoption
    Then note 098's rule says "promoted_efficiency"
    And the frontier says it is not eligible

  Scenario: B131.12 The probe sweep adopts only its largest frontier gain
    Given a frontier run whose prompt probe gained 2 of 10 and harness probe gained 4 of 10, both eligible
    When the sweep's adoption is decided
    Then harness is adopted, naming the ranking
    And nothing is adopted before every layer has probed

  Scenario: B131.14 A piece is carried only when its discounted frontier gain holds
    Given a previous iteration that adopted a model option gaining 1 of 10 from 6 and a prompt gaining 3 more, with a sealed gain of a quarter of the panel's
    When the next start is decided
    Then the context is carried and the option is not
    And each piece's decision is recorded with its gain, discount and reason

  Scenario: B131.14 Without a sealed measurement, half of a panel gain is assumed to hold
    Given a previous iteration that adopted a model option gaining 1 of 10 from 6 and a prompt gaining 3 more, without a sealed measurement
    When the next start is decided
    Then the optimism is 0.5 and says it is assumed

  Scenario: B131.15 The next iteration starts from the previous posteriors, widened, and probes every layer
    Given a previous iteration that adopted a model option gaining 1 of 10 from 6 and a prompt gaining 3 more, with a sealed gain of a quarter of the panel's
    When the next start is decided
    Then each layer's prior is its previous posterior widened by 0.05
    And a run planned with them probes every layer once before any steps twice

  Scenario: B131.16 A model option rejected against the same configuration is settled
    Given a previous iteration whose model option "gemma" was no gain against the start
    When the next start is decided
    Then "gemma" is settled against a start with the same context, harness and curriculum
    And "gemma" is not settled against a start with another context

  Scenario: B131.17 Failing train tasks carry over to the next targets
    Given a previous iteration whose start's context failed train task "7" and passed "8"
    When the next start is decided
    Then the carried failing tasks are "7"
    And the next iteration's first targets begin with "7"

  Scenario: B131.18 The chain reports its trajectory
    Given two finished iterations of a chain, the second carrying the first's context
    When the chain is reported twice
    Then the two reports are equal
    And the trajectory runs from the first iteration's start to the second's end
    And the second iteration lists what it carried
