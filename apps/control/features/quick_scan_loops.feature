Feature: Learning loops in phases
  A phased experiment of three learning loops on the synthetic world: each loop measures its
  start, plans, plays every intervention as a branch of its start, adopts at its end (a lone
  positive branch confirmed on fresh pairs, two or more validated together) and ends with a
  finding. Offline. Design notes 138 and 139.

  Scenario: B138.2 A planner's discarded answer gives the fixed plan, and says why
    Given a phased chain of three loops whose planner's answers are cut off at their limit
    When it runs on the synthetic world
    Then every loop's plan is the fixed plan and says "the planner's reply was cut off at its token limit"

  Scenario: B138.3 An attempt refused before its panel counts, plays nothing and says why
    Given a phased chain of three loops whose second attempt of each phase is refused
    When it runs on the synthetic world
    Then loop 2's second attempt is "nothing_proposed" with "refused before its panel"
    And it played no episode
    And loop 2 still made at most 3 attempts

  Scenario: B138.16 A candidate stopped for futility is never adopted
    Given a phased chain of three loops where every model option is far worse
    When it runs on the synthetic world
    Then every model option's panel stopped for futility before the panel's end
    And no step stopped for futility is adopted or positive

  Scenario: B138.11 Each loop's log holds its start, its plan, its branches, its finding and its stop, in order
    Given a phased chain of three loops
    When it runs on the synthetic world
    Then loop 1's log holds, in order, its start, its plan, its model steps, its phase's end and its stop
    And loop 2's log holds, in order, its start, its diagnosis, its plan, its prompt steps, its phase's end and its stop

  Scenario: B139.7 The loops run the layers the spec lists, in turn
    Given a phased chain of three loops
    When it runs on the synthetic world
    Then the loops' phases are "model", "prompt" and "harness"

  Scenario: B138.13 The model loop plays every option one after another
    Given a phased chain of three loops
    When it runs on the synthetic world
    Then loop 1 played each of the spec's 3 model options once, attempts 1 to 3 of 3
    And every model option played against the loop's start

  Scenario: B139.20 A models loop's plan names the options it plays, in their order
    Given a phased chain of three loops
    When it runs on the synthetic world
    Then loop 1's dossier names its model options in the order they play
    And loop 1's plan tries each option it played, in that order, by its branch's label

  Scenario: B138.14 A loop that writes changes diagnoses its start first
    Given a phased chain of three loops where prompt changes help a lot
    When it runs on the synthetic world
    Then loop 2 diagnosed its start on 10 train tasks before its plan

  Scenario: B139.9 A positive branch does not end the loop, and adopts nothing by itself
    Given a phased chain of three loops where the prompt's first and third attempts help and add up
    When it runs on the synthetic world
    Then loop 2 played all 3 of its interventions
    And loop 2's first intervention is "positive" and the configuration in effect after it is the loop's start

  Scenario: B139.8 Every intervention is a branch of the loop's start, and the start is not played again
    Given a phased chain of three loops where the prompt's first and third attempts help and add up
    When it runs on the synthetic world
    Then every intervention of loop 2 played against loop 2's start
    And loop 2 played no episode of its start

  Scenario: B139.10 A lone positive branch is confirmed on fresh pairs and no validation runs
    Given a phased chain of three loops where only the prompt's second attempt helps
    When it runs on the synthetic world
    Then loop 2 confirmed intervention 2 on fresh pairs and ran no validation
    And loop 2 adopted intervention 2 because its confirmation held
    And loop 2's figures are intervention 2's panel against the start

  Scenario: B139.12 Two positive branches are combined and validated against the start's outcomes
    Given a phased chain of three loops where the prompt's first and third attempts help and add up
    When it runs on the synthetic world
    Then loop 2 validated interventions 1 and 3 together, and confirmed nothing on fresh pairs
    And the validation played against loop 2's start's outcomes
    And loop 2 adopted the combination
    And loop 2's figures are the validation's
    And loop 3 starts from the combination

  Scenario: B139.15 A validation's record names the steps it combines
    Given a phased chain of three loops where the prompt's first and third attempts help and add up
    When it runs on the synthetic world
    Then loop 2's validation names the steps of interventions 1 and 3 and each part's source

  Scenario: B139.4 A validation that does not hold adopts nothing, adds no loop, and passes its note on
    Given a phased chain of three loops where the prompt's first and third attempts help alone but not together
    When it runs on the synthetic world
    Then loop 2 adopted nothing and ran one validation
    And loop 2's end records the unconfirmed combination
    And loop 2 diagnosed the combination after its validation
    And loop 3's dossier holds the combination's note with its leads
    And the experiment ran 3 loops

  Scenario: B139.3 With no positive branch no confirmation or validation runs, and the loop has no figures
    Given a phased chain of three loops where every model option is far worse
    When it runs on the synthetic world
    Then loop 1 ran no confirmation or validation
    And loop 1's end records no gain and no adopting step

  Scenario: B138.19 A loop starts from the loop before's end and plans on what it found
    Given a phased chain of three loops where prompt changes help a lot
    When it runs on the synthetic world
    Then loop 3 starts from loop 2's adopted context
    And loop 3's dossier holds the baseline condition and loop 2's finding

  Scenario: B139.7 A listed repeat of a settled model layer runs, and its plan says which loop settled it
    Given a phased chain whose loops are model, prompt and model, where every model option is far worse
    When it runs on the synthetic world
    Then loop 1's phase settled the model layer
    And loop 3 runs the model layer and its plan says it was settled by learning loop 1

  Scenario: B139.14 A loop's interventions change only its layer's piece
    Given a phased chain of three loops where prompt changes help a lot
    When it runs on the synthetic world
    Then every intervention of loop 2 changes the context only
    And every intervention of loop 3 changes the harness only

  Scenario: B138.18 Every loop ends with a finding that gives an interval, and figures only when it adopted or validated
    Given a phased chain of three loops
    When it runs on the synthetic world
    Then every loop's finding gives a 95% interval
    And only a loop that adopted or validated records a gain
    And every finding of a loop that adopted nothing says the gain the scan cannot detect

  Scenario: B141.7 A harness attempt's variants are screened and the best plays its panel
    Given a phased chain of three loops whose harness variants differ
    When it runs on the synthetic world
    Then each of loop 3's harness attempts screened its 3 variants on the diagnosis's points
    And each attempt that played chose one variant, and its branch played that variant

  Scenario: B141.8 An attempt whose every variant is screened out ends without a panel and counts
    Given a phased chain of three loops whose harness variants all break the agent
    When it runs on the synthetic world
    Then every harness attempt of loop 3 was screened out before its panel and played no episode
    And loop 3 still made 3 attempts

  Scenario: B141.1 Model options and rewritten instructions are not screened
    Given a phased chain of three loops
    When it runs on the synthetic world
    Then loops 1 and 2 ran no screen

  Scenario: B141.7 A screen that fails is recorded and the attempt's first variant plays its panel
    Given a phased chain of three loops whose harness variants differ and whose screen fails
    When it runs on the synthetic world
    Then each of loop 3's played harness attempts recorded a failed screen and played its first variant
