Feature: The organisation map is one typed document with owners per section and invariants
  Objectives, roles, steps, controls and capacity per unit, with mandatory invariants checked
  before any simulation; the optimiser may propose roles and steps only, through a strict
  gate. A workspace without the document runs on its seed: today's single-agent desks.
  Design note 110; ADR organisation.

  Background:
    Given the reference workspace's seeded organisation

  Scenario Outline: B110.1 A document that does not hold together is refused naming the path
    Given the document is changed so that <change>
    When it is loaded against the workspace
    Then it is refused naming "<path>"

    Examples:
      | change                                                   | path                       |
      | it has a section "teams"                                 | teams                      |
      | it has a unit "warehouse"                                | warehouse                  |
      | retail's step "resolve" names the role "nobody"          | nobody                     |
      | retail has a step "check" after "nothing"                | nothing                    |
      | retail has the step "resolve" twice                      | resolve                    |
      | retail's step "resolve" runs when "refund is big"        | when                       |
      | retail's role "resolver" uses the tool "toggle_roaming"  | toggle_roaming             |
      | retail's role "resolver" is filled by "ben"              | ben                        |
      | retail's step "resolve" reads "toggle_roaming"           | toggle_roaming             |

  Scenario Outline: B110.2 A missing or broken invariant is refused naming it and the unit
    Given the document is changed so that <change>
    When its invariants are checked
    Then it is refused naming "<invariant>" and "<unit>"

    Examples:
      | change                                                                    | invariant                    | unit   |
      | it lists no "ai_disclosure"                                               | ai_disclosure                | -      |
      | its disclosure is empty                                                   | ai_disclosure                | -      |
      | retail has no person role                                                 | human_path_on_every_case     | retail |
      | retail's control on "return_delivered_order_items" requires the role "resolver" | maker_is_not_checker | retail |
      | retail's person role has a step without a packet                          | checker_evidence_from_record | retail |

  Scenario Outline: B110.3 The optimiser may not touch people's sections
    Given a change by the optimiser that <change>
    When the gate checks the change
    Then it is refused naming "<path>"

    Examples:
      | change                                   | path                       |
      | edits the disclosure                     | objectives                 |
      | removes an invariant                     | invariants                 |
      | adds a control to retail                 | units.retail.controls      |
      | doubles retail's reviewers               | units.retail.capacity      |
      | removes the unit "airline"               | units.airline              |

  Scenario: B110.3 A person may change people's sections when the result holds
    Given a change by a person that doubles retail's reviewers
    When the gate checks the change
    Then it passes

  Scenario: B110.4 The optimiser may propose roles and steps that keep the invariants
    Given a change by the optimiser that splits retail's step into an intake and a resolution
    When the gate checks the change
    Then it passes

  Scenario: B110.4 A proposal that breaks an invariant is refused naming it
    Given a change by the optimiser that gives retail's person role a step without a packet
    When the gate checks the change
    Then it is refused naming "checker_evidence_from_record"

  Scenario: B110.5 The seed is today's single-agent desks, with a person and the invariants
    Then each department has one agent role "resolver" filled by every agent badged there
    And each department has a person role "supervisor" with 2 people, 8 minutes per review and office hours
    And each department has one step "resolve" on the resolver
    And the document lists the four invariants and loads and holds them

  Scenario: B110.7 The digest names the document
    When its digest is taken twice
    Then the two are equal, and a change to any role's charter changes it
