Feature: An adapter's rules and its kit
  An adapter is Python a user's agent writes. One standard-library module holds the rules its
  source must pass before any of it runs, and one holds the kit it builds items with; both
  are imported by the loader and mounted read-only beside the sandbox's worker, which checks
  again. Design note 163 §3.

  Scenario: B163.1 An import outside the list is refused with the rule and the line
    Given an adapter source that imports os on line 2
    When its source is checked
    Then it is refused under the rule "import" on line 2
    And nothing in it was executed

  Scenario: B163.1 A source over the size limit is refused
    Given an adapter source of 60001 characters
    When its source is checked
    Then it is refused under the rule "size"

  Scenario: B163.1 The listed modules and the kit are allowed
    Given an adapter source that imports json, re, datetime and the kit
    When its source is checked
    Then it is not refused

  Scenario: B163.3 The kit refuses a reserved attribute as it builds
    Given a record
    When the kit builds a span from it with the attribute "habitat.sealed"
    Then the kit refuses it, naming "habitat.sealed"

  Scenario: B163.14 The kit refuses a span that ends before it starts
    Given a record
    When the kit builds a span from it that ends a second before it starts
    Then the kit refuses it, naming "end"

  Scenario: The kit reads what sources do to values
    Then the kit reads "2026-11-02T08:00:01.5Z", 1793606401.5, 1793606401500 and 1793606401500000000 as the same nanoseconds
    And the kit's typed reading turns "412" into 412, "true" into true and a JSON object's text into a mapping
