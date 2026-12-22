Feature: Customer styles are environment changes
  A customer's style ("impatient", "vague") changes how hard a task is, so it lives only in an
  environment variant's customer section, beside patience, inside the variant's id. Design note
  122, extending note 026.

  Scenario: B122.9 A style outside an environment variant is refused
    Given a comparison spec that sets a customer style
    When it is loaded
    Then it is refused naming "style"

  Scenario: B122.9 A style longer than 400 characters is refused
    Given an environment variant whose customer style has 401 characters
    When it is loaded
    Then it is refused naming "customer.style"

  Scenario: B122.10 A style changes the variant and is marked
    Given an environment variant with the customer style "Impatient; answers in short sentences."
    When its id is computed
    Then it differs from the same variant without the style
    And a result on it is marked as not comparable to τ's published results
