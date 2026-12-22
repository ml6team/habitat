Feature: Model roles follow one grammar
  Every model call names a role: what the model is for, never which provider serves it.
  Simulated people answer through `person.*` roles. Design notes 003 and 070.

  Scenario Outline: B070.2 Names outside the grammar are not roles
    Then "<name>" is not a role

    Examples:
      | name             |
      | person           |
      | person.          |
      | persons.reviewer |
      | person.Reviewer  |

  Scenario Outline: B070.2 Each family names its role
    Then "<name>" is a role

    Examples:
      | name                |
      | person.desk_reviewer     |
      | customer.retail     |
      | agent.ava.resolve   |
      | judge.tone          |
