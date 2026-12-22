Feature: The report of an adapter's try or load
  Habitat computes the report over the records in, the items out and the rows derived. Its
  blocking checks stop a proposal or a load; its advisory findings decide nothing. It is the
  authoring agent's feedback and the person's review. Design note 163 §6.

  Scenario: B163.3 An item that sets a reserved attribute fails validity and names its records
    Given a group of two records
    And an adapter whose span sets the attribute "<attribute>"
    When the report is made
    Then validity fails naming "<attribute>" and the span's records

    Examples:
      | attribute            |
      | habitat.run          |
      | habitat.load         |
      | habitat.sealed       |
      | habitat.source.trace |
      | habitat.partition    |

  Scenario: B163.4 A record in no item and no skip fails accounting and is named
    Given a group of three records
    And an adapter that makes spans of the first two records only
    When the report is made
    Then accounting fails naming the third record's pointer

  Scenario: B163.4 A skip accounts for its records
    Given a group of three records
    And an adapter that makes spans of the first two records and skips the third with a reason
    When the report is made
    Then accounting holds
    And the report counts one record skipped with its reason

  Scenario: B163.5 An adapter whose items differ between two calls fails determinism
    Given a group of two records
    And an adapter that counts its calls and puts the count on its span
    When the report is made
    Then determinism fails naming the group's key

  Scenario: B163.6 A fixture that does not give its expected items fails, with the difference
    Given the shipped langfuse adapter with its expected items changed in one span's name
    When its fixture is checked
    Then the fixture check fails
    And the difference names the span and both names

  Scenario: B163.14 A span that ends before it starts fails validity
    Given a group of two records
    And an adapter whose span ends before it starts
    When the report is made
    Then validity fails naming "end"

  Scenario: B163.14 A span key repeated within its trace fails validity
    Given a group of two records
    And an adapter that gives both spans the same key in one trace
    When the report is made
    Then validity fails naming the repeated key

  Scenario: B163.14 Token counts are whole and not negative
    Given a group of two records
    And an adapter whose model span has -3 input tokens
    When the report is made
    Then validity fails naming "gen_ai.usage.input_tokens"

  Scenario: B163.27 A field on at least half the records that no adapter read is listed with its fill rate
    Given a group of four records, three of them with a field "usage.total"
    And an adapter that makes spans without reading "usage.total"
    When the report is made
    Then the unread fields list "usage.total" at 75%
    And the report does not fail for it

  Scenario: B163.23 The report flags messages as JSON strings and deprecated names
    Given a group of two records
    And an adapter whose model span carries messages as JSON text and gen_ai.system
    When the report is made
    Then the older forms list messages as JSON strings and the name "gen_ai.system"
    And the report does not fail for them

  Scenario Outline: B163.6 Every shipped adapter's fixture gives its expected items
    Given the shipped adapter "<adapter>"
    When its own fixture is checked
    Then the fixture check passes

    Examples:
      | adapter    |
      | langfuse   |
      | otel-genai |
