Feature: Diagnose the process, fire only the catalogue rows its constraints call for, and accept a change only on paired evidence
  The diagnosis names the capacity constraint, splits waiting by cause and names the quality
  constraint; four catalogue rows fire on their triggers; each is a typed operator on the
  organisation map, checked by the strict gate, simulated against the base on the same cases
  and accepted only if the objective improves within the counter-measures' tolerances.
  Design note 113, part 1.

  Background:
    Given a retail unit whose resolver has 3 agents and whose supervisor is 1 person on office hours, approving refunds above 50
    And a simulation of 10 days at 6 cases an hour with seed 4

  Scenario Outline: B113.1 An operator on something the document lacks is refused
    When the operator <operator> is applied
    Then it is refused naming "<name>" and the document is unchanged

    Examples:
      | operator                                       | name      |
      | set_people on "warehouse" "supervisor"         | warehouse |
      | set_limit on "retail" "resolver" "credit_eur"  | credit_eur |
      | merge_steps on "retail" "resolve" "check"      | check     |
      | parallelise on "retail" "audit"                | audit     |

  Scenario: B113.2 A change the gate refuses is not simulated; added capacity goes to a person
    When the designer evaluates add_capacity on retail's supervisor
    Then it is not simulated and is reported as a proposal for a person naming "units.retail.capacity"

  Scenario: B113.3 The saturated person is the capacity constraint, and waiting splits by cause
    When the base design is simulated and diagnosed
    Then the capacity constraint is "retail.supervisor"
    And every activity's waiting is its unavailability plus its contention

  Scenario: B113.4 Where rework sends cases back is the quality constraint
    Given a rework chance of 0.25 on "approve"
    When the base design is simulated and diagnosed
    Then the quality constraint is "retail.resolve"

  Scenario: B113.5 Only the rows the constraint calls for fire
    When the base design is simulated and diagnosed
    Then the rows that fire are "add_capacity" and "exception_routing"

  Scenario: B113.6 Each operator gives a valid document changed only at its target
    When each of the four operators is applied where it can be
    Then each result loads, keeps its invariants and differs from the base only at its target

  Scenario: B113.7 A change is accepted only if the objective improves within the tolerances
    When exception_routing raises the resolver's limit to 150 and is evaluated on lead time with a tolerance of 25% on the share of cases a person decides
    Then both designs met the same cases
    And it is rejected naming the share of cases a person decides
    When the tolerance on the share of cases a person decides is 100%
    Then it is accepted

  Scenario: B113.8 The designer's change, a random change and a person's redesign on one seed
    Given a person's redesign that adds a second reviewer
    When the arms are evaluated
    Then the base, the designer's change, a random change and the person's redesign are each reported with lead time and the share of cases a person decides, on the same cases
