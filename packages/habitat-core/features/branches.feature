Feature: A learning loop's interventions are branches, validated together
  Every intervention is a branch of the loop's start; a positive branch is not adopted until
  the loop's end decides; two or more positive branches are combined; time to successful
  resolution breaks ties for models and harness on a self-hosted profile; one layer per loop,
  in a stated order. Design note 139.

  Scenario Outline: B139.1 A phased spec whose loops or seeds do not fit is refused naming the field
    When a phased spec configuring the model, prompt and harness layers sets <field>
    Then it is refused naming "<path>"

    Examples:
      | field                                   | path  |
      | loops to model, prompt and environment  | loops |
      | seeds to 0 and 1 without loops          | seeds |
      | loops to model and prompt, with 3 seeds | seeds |

  Scenario: B139.1 A phased spec whose loops and seeds fit loads
    When a phased spec configuring the model, prompt and harness layers sets loops to harness, model and harness with 3 seeds
    Then it loads

  Scenario: B139.6 Without loops, loop n runs the n-th layer the spec configures in the order model, prompt, harness, environment
    Given a phased spec configuring the environment, harness, prompt and model layers with 4 seeds
    Then its loops run "model", "prompt", "harness" and "environment"

  Scenario: B139.7 With loops, loop n runs the n-th layer it names, a repeat included
    Given a phased spec configuring the model and prompt layers whose loops are prompt, model and prompt
    Then its loops run "prompt", "model" and "prompt"

  Scenario: B139.17 A model candidate as good and 30% faster to a successful resolution is promoted for efficiency on a self-hosted profile
    Given an unpriced comparison where the candidate won 4 and lost 1 of 39 items, 15% faster an episode and 30% faster to a successful resolution
    Then under seconds per episode it is not promoted
    And under time to successful resolution, as a model or harness candidate, it is promoted for efficiency
    And under time to successful resolution, as a context or environment candidate, it is not

  Scenario: B139.17 A candidate as good but only 10% faster to a successful resolution is not promoted for efficiency
    Given an unpriced comparison where the candidate won 4 and lost 1 of 39 items, 9% slower an episode and 10% faster to a successful resolution
    Then under time to successful resolution, as a model or harness candidate, it is not promoted

  Scenario: B139.17 The look's efficiency route reads time to successful resolution for a model candidate
    Given an incumbent's panel of 13 tasks at 3 seeds
    When a model candidate has finished every task's first seed as the incumbent did, at the same seconds an episode and with one more pass
    Then the look's efficiency route is open under time to successful resolution
    And it is closed under seconds per episode

  Scenario: B139.21 A model option level with its start and 36% faster to a successful resolution is positive on the tie-breaker
    Given an unpriced comparison where the candidate won 3 and lost 3 of 39 items, 36% faster an episode and 36% faster to a successful resolution
    Then under the tie-breaker, as a model or harness candidate, it is promoted for efficiency
    And under the tie-breaker, as a context or environment candidate, it is not
    And without the tie, as a model or harness candidate, it is not promoted

  Scenario: B139.21 A model option more than 5 points behind its start is no tie, however much faster
    Given an unpriced comparison where the candidate won 1 and lost 3 of 39 items, 36% faster an episode and 25% faster to a successful resolution
    Then under the tie-breaker, as a model or harness candidate, it is not promoted

  Scenario: B139.21 The look does not stop a level model option that is much faster to a successful resolution
    Given an incumbent's panel of 13 tasks at 3 seeds
    When a model candidate has finished 30 of the 39 items level with the incumbent, won 2 and lost 2, 36% faster an episode
    Then under the tie-breaker the look keeps it on its panel
    And under the tie-breaker a context candidate the same is stopped for futility

  Scenario: B139.18 Two positive model options within 5 points of each other go to the faster to a successful resolution
    Given two positive model options, one +12 pts at 800 seconds a resolution, one +9 pts at 500
    Then the option at 500 seconds a resolution is chosen
    And with the second at +6 pts, the option at +12 pts is chosen

  Scenario: B139.11 Two positive playbook branches combine into one playbook, the larger gain's items first
    Given a start whose playbook holds items p1 and p2
    And a branch of +12 pts that adds p3 "Check the order is delivered before an exchange"
    And a branch of +8 pts that adds p3 "Ask for the new item ids before an exchange" and p4 "Check the order is delivered before an exchange"
    When the two branches are combined
    Then the combination's playbook holds p1, p2, "Check the order is delivered before an exchange" and "Ask for the new item ids before an exchange", in that order
    And every item id is distinct
    And each added item names the branch it came from

  Scenario: B139.5 Two positive branches that rewrite the same module's instructions keep the larger gain's
    Given a start with resolve instructions "Help the customer."
    And a branch of +7 pts whose resolve instructions are "Help the customer; look up the order first."
    And a branch of +11 pts whose resolve instructions are "Help the customer; confirm every write."
    When the two branches are combined
    Then the combination's resolve instructions are "Help the customer; confirm every write."
    And the +7 pts branch is left out because its resolve instructions are the same component as the +11 pts branch's, which gained more

  Scenario: B139.11 Two positive harness branches combine their plugins by name and their settings by key
    Given a start harness with max_steps 40 and no plugins
    And a harness branch of +9 pts that sets max_steps to 30 and adds the plugin "return_guard"
    And a harness branch of +6 pts that sets max_steps to 50, adds the middleware "lookup_first" and the plugin "exchange_repair"
    When the two harness branches are combined
    Then the combination has max_steps 30, the middleware "lookup_first" and the plugins "exchange_repair" and "return_guard"
    And the +6 pts branch's max_steps is left out as the same setting as the +9 pts branch's, which gained more

  Scenario: B139.3 A loop with no positive branch says so, with the best branch's result against its start's panel
    Given an incumbent's panel of 13 tasks at 3 seeds
    When a context loop's best branch won 3 and lost 2 of 39 items and none was positive
    Then its finding starts "No intervention was positive: the best, intervention 1"
    And it says the result was against the start's panel and the smallest gain the scan detects

  Scenario: B139.10 A loop adopting its one positive branch says it was confirmed on fresh pairs
    Given an incumbent's panel of 13 tasks at 3 seeds
    When learning loop 2's one positive branch, a new playbook, won 9 and lost 2 of 39 items and was confirmed 6 to 2 on 8 fresh pairs
    Then its finding starts "Learning loop 2: context adopts intervention 1, a new playbook:"
    And it says "confirmed on 8 fresh pairs"

  Scenario: B139.12 A loop adopting a validated combination names the interventions it combined
    Given an incumbent's panel of 13 tasks at 3 seeds
    When learning loop 2's validation of interventions 1 and 3 won 8 and lost 2 of 39 items
    Then its finding starts "Learning loop 2: context adopts interventions 1 and 3 together:"
    And it says the smallest gain the scan detects

  Scenario: B139.19 An unconfirmed combination's note holds what a new learning plan needs, and is the same from the same records
    Given a context loop whose interventions 1 and 2 were positive and whose validation of them gained nothing
    When its note is derived twice from its records
    Then the two notes are the same
    And the note holds the start, each branch's aim, change, result, and the items it fixed and broke
    And it holds the combination's parts, its result and the items it played
    And it holds, per item, the start's, each branch's and the combination's outcome
    And it counts the items each branch fixed alone that the combination lost
    And it holds the combination's diagnosed failure clusters
    And its first lead is the best positive branch alone, confirmed on fresh pairs
    And its second lead is the combination without the branch whose fixed items it lost most
    And when both branches addressed one failure pattern, its third lead names the lower-ranked branch, the other and the pattern

  Scenario: B140.7 Learning loops are named by their layer
    Then loop 1 of "model" reads "Learning loop 1: models"
    And loop 2 of "prompt" reads "Learning loop 2: context"
    And loop 3 of "harness" reads "Learning loop 3: harness"
    And loop 4 of "environment" reads "Learning loop 4: environment"
