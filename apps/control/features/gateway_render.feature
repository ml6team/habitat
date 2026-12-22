Feature: Rendering the gateway's configuration says what is not verified
  `habitat gateway render` writes the configuration and the run's keys, and lists every
  route marked to verify, with why, so a person sees what M2b must check before a Fast
  number is quoted. Design note 070.

  Scenario: B070.7 Routes marked to verify are listed
    Given the Fast profile with a project variable set
    When "habitat gateway render" runs for the fast profile
    Then it writes the configuration
    And it lists "person.desk_reviewer" and "person.gate_approver" as to verify, with the reason
    And the written configuration and keys contain no credential value
