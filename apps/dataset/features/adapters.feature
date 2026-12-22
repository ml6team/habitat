Feature: Adapters are tried, saved, proposed and approved before a load names them
  The authoring agent tries an adapter on a staged source and reads the report; a try writes
  no row but the adapter's version. A proposal plays it over the whole source and asks a
  person; a load names only versions a person approved for this environment.
  Design note 163 §7, §8 and §9.

  Scenario: B163.1 A try of an adapter that imports a module outside the list runs nothing
    Given a staged source
    And an adapter whose source imports subprocess on line 3
    When it is tried
    Then the report's source check fails under the rule "import" on line 3
    And the sandbox was not asked to run it

  Scenario: B163.2 A try the sandbox ends as a violation returns the report and nothing else
    Given a staged source
    And an adapter the sandbox ends as a violation
    When it is tried
    Then the report's sandbox check fails naming the violation
    And the try returns no items and no derived shape

  Scenario: B163.6 A proposal whose fixture does not give its expected items is refused with the difference
    Given a staged source
    And an adapter whose fixture's expected items differ from what it gives
    When it is proposed
    Then the proposal is refused with the difference

  Scenario: B163.7 A fixture holding a case's value is refused, naming its place and not the value
    Given a staged source whose records hold the value "Rosalind Franklin-Okafor"
    And an adapter whose fixture holds that value in one record
    When it is proposed
    Then the proposal is refused naming the fixture file and the field
    And the refusal does not hold the value

  Scenario: B163.7 An adapter literal holding a case's value is refused
    Given a staged source whose records hold the value "Rosalind Franklin-Okafor"
    And an adapter whose adapter.py holds that value as a literal on line 4
    When it is proposed
    Then the proposal is refused naming adapter.py and line 4
    And the refusal does not hold the value

  Scenario: B163.7 A value found in more than 1% of the records is not case data
    Given a staged source whose records hold the type name "ChatCompletion.create" in every record
    And an adapter whose fixture holds that value
    When its fixture is screened against the source
    Then nothing is found

  @docker
  Scenario: B163.10 Changed files under a saved name and version are refused
    Given the adapter "demo" version 1 saved
    When files that differ are saved as "demo" version 1
    Then the save is refused: a changed adapter is a new version
    And saving the same files again is the same version

  @docker
  Scenario: B163.28 A try returns items, the report and the shape, and writes no row but the version
    Given the synthetic support-desk export staged as "support-desk"
    When the shipped langfuse adapter is tried on 10 groups
    Then the try returns items, the report and the derived shape
    And no row was written outside intake.adapters

  @docker
  Scenario: B163.8 A load naming a version not approved here is refused and writes nothing
    Given the synthetic support-desk export staged as "support-desk"
    And an adapter version saved and proposed, not approved
    When a load spec naming it is submitted
    Then it is refused naming the adapter and its version
    And nothing is written

  @docker
  Scenario: B163.9 An approval in one environment does not count in another
    Given an adapter version approved in the lab's environment
    And the synthetic support-desk export staged as "support-desk" in the export's environment
    When a load spec in the export's environment names that version
    Then it is refused until it is approved there

  @docker
  Scenario: B163.32 A person's approval is recorded and the load is accepted
    Given the synthetic support-desk export staged as "support-desk"
    And an adapter version saved and proposed
    When a person approves it with a reason
    Then AdapterApproved records the person, the digest and the environment
    And a load spec naming that version is accepted and loads
