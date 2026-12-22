Feature: The proof run: a registered comparison on owned models, written by the lab runner
  One agent, one layer, whole episodes: the layer comparison (note 105) with its learner on
  the lab runner model, its budgets in hosted-equivalent euros on a profile whose models carry
  no price, a calibration ladder that picks the agent's model, and a report that says how the
  run ended. Design note 145, part 1.

  Scenario: B145.2 A comparison spec naming a lab runner its profile does not declare is refused, naming those it declares
    Given a comparison spec whose lab_runner is "codex"
    When it is checked against a profile that declares the lab runners "anthropic" and "claude-code"
    Then it is refused at "lab_runner" naming "anthropic, claude-code"

  Scenario: B145.2 A comparison spec naming a lab runner its profile declares is accepted
    Given a comparison spec whose lab_runner is "claude-code"
    When it is checked against a profile that declares the lab runners "anthropic" and "claude-code"
    Then it is accepted

  Scenario: B145.2 A comparison spec without a lab runner, a cost axis or seeds keeps its digest
    Then a comparison spec that names none of them dumps none of their fields

  Scenario: B145.1 On a profile whose models carry no price, a spec without a cost axis is refused naming the field
    Given a comparison spec without a cost axis
    When it is checked against a profile whose agent model "local-9b" carries no price
    Then it is refused at "cost_axis" naming "tokens_priced_as_hosted"
    And the refusal names "local-9b"

  Scenario: B145.1 On the cost axis, a model without a hosted equivalent is refused naming the model
    Given a comparison spec on the cost axis "tokens_priced_as_hosted"
    When it is checked against a profile whose agent model "local-9b" carries no price
    Then it is refused at "cost_axis" naming "local-9b"
    And the refusal names "hosted_equivalents"

  Scenario: B145.1 On the cost axis, the plan says in words what the budgets are metered in
    Given a comparison spec on the cost axis "tokens_priced_as_hosted"
    When it is checked against a profile whose agent model "local-9b" is priced as the hosted "hosted-small"
    Then it is accepted
    And its plan says the budgets are in hosted-equivalent euros, "local-9b" priced as "hosted-small", and that nothing is paid

  Scenario: B145.1 On a priced profile a spec needs no cost axis, and its plan says nothing of one
    Given a comparison spec without a cost axis
    When it is checked against a profile whose every model carries a price
    Then it is accepted
    And its plan has no cost axis line

  Scenario: B145.1 A local agent harness as the lab runner is counted in tokens, never priced
    Given a comparison spec on the cost axis "tokens_priced_as_hosted" whose lab_runner is "claude-code"
    When it is checked against a profile whose lab runner is a harness without a price
    Then it is accepted
    And its plan says the lab runner's tokens are counted and not charged to a layer's euros

  Scenario: B145.1 An API lab runner without a price is refused: its calls are spend
    Given a comparison spec on the cost axis "tokens_priced_as_hosted" whose lab_runner is "anthropic"
    When it is checked against a profile whose lab runner is an API without a price
    Then it is refused at "lab_runner" naming "price"

  Scenario: B145.5 A comparison that ended by futility says so in the report's first line
    Given a finished comparison whose prompt candidate stopped for futility
    When its report is rendered
    Then the report's first line starts with "# No better" and says "stopped for futility"

  Scenario: B145.5 A comparison that ended at the cap says so in the report's first line
    Given a finished comparison whose prompt candidate ended inconclusive at the cap
    When its report is rendered
    Then the report's first line starts with "# Not settled" and says "inconclusive at the cap"

  Scenario: B145.5 A graduation is said in the same place
    Given a finished comparison whose prompt candidate graduated
    When its report is rendered
    Then the report's first line starts with "# Graduated" and says "graduated after"

  Scenario: B145.5 A layer that proposed nothing is said in the first line too
    Given a finished comparison whose prompt layer proposed nothing
    When its report is rendered
    Then the report's first line starts with "# No candidate" and says "proposed nothing"

  Scenario: B145.5 Blocks that ended before the rule did are not settled, and the first line says why
    Given a finished comparison whose blocks ended before the rule stopped its candidate
    When its report is rendered
    Then the report's first line starts with "# Not settled" and says "ended early"

  Scenario: B145.4 The report gives pass rates on write-required tasks and on the others apart, beside the claim
    Given a finished comparison whose prompt candidate graduated
    And its pairs say which tasks' gold makes a write
    When its report is rendered
    Then the claim's section gives both arms' pass rates on write-required tasks and on the others
    And they add up to each arm's overall pass rate in the same section

  Scenario: B145.4 A split the record does not hold reads "not known", never a guess
    Given a finished comparison whose prompt candidate graduated
    When its report is rendered
    Then the claim's section says the write-required split is not known

  Scenario: B145.4 The claim comes with its estimate and interval, seconds and tokens per resolved task, and how the run ended
    Given a finished comparison whose prompt candidate graduated
    And its episodes' seconds and tokens are on record
    When its report is rendered
    Then the claim's section gives the estimate with its interval
    And the claim's section gives each arm's seconds and tokens per resolved task
    And the claim's section says how the run ended

  Scenario: B145.4 Seconds and tokens the record does not hold read "not known"
    Given a finished comparison whose prompt candidate graduated
    When its report is rendered
    Then the claim's section says seconds and tokens per resolved task are not known
