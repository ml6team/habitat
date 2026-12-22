Feature: τ's task sets beyond the catalogue
  The τ pack's catalogue for a domain stays τ's `base` set; a task of any other set of the
  domain is served by its id, and the pack lists a set's tasks outside the catalogue with
  their case types. Needs τ's data (`TAU2_DATA_DIR`). Design note 104.

  Scenario: B104.7 Telecom's full set lists the tasks outside the catalogue with their case types
    Given τ's telecom domain
    When the pack lists the "full" task set outside the catalogue
    Then it lists 2171 tasks
    And their case types are "mms_issue" 1935, "mobile_data_issue" 218 and "service_issue" 18
    And none of them is a catalogue task

  Scenario: B104.7 A task of the full set is found by its id and builds its environment
    Given τ's telecom domain
    And a task of the "full" set outside the catalogue
    When the pack looks the task up by its id
    Then it finds the task and builds its environment

  Scenario: B104.3 A task set the domain does not have is refused
    Given τ's telecom domain
    When the pack lists the "enormous" task set
    Then it is refused naming the set "enormous"
