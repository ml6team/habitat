Feature: The customer simulator's returned model versions are on its usage
  The baseline condition's fingerprint holds the model version the provider returned on every
  call, the customer simulator's included (note 119). Pure functions on replies built in the
  test. Design note 119.

  Scenario: B119.3 The customer's usage names the model versions its calls were answered by
    Given a customer whose role is "customer.retail"
    When its model answers as "gemini-3.1-flash-lite-001", then twice as "gemini-3.1-flash-lite-002"
    Then its usage names the returned models "gemini-3.1-flash-lite-001" and "gemini-3.1-flash-lite-002", in that order
    And its usage counts 3 calls
