Feature: Extension points are protocols, checked precisely
  Users bring environments, customers, harnesses and graders as objects that
  conform structurally. A non-conforming object gets a precise list of what is
  missing. Design notes 002 and 012.

  Scenario: B002.12 A pack missing members is reported precisely
    Given an environment pack object without "step" and "snapshot"
    When it is checked against the EnvironmentPack protocol
    Then the missing members "step" and "snapshot" are reported

  Scenario: B002.12 A conforming pack passes
    Given an environment pack object with every member
    When it is checked against the EnvironmentPack protocol
    Then nothing is reported

  Scenario: B012.1 A pack module whose environment lacks members is refused when loaded
    Given a workspace whose pack builds environments without "step" and "snapshot"
    When its environments are loaded
    Then loading is refused naming "step" and "snapshot"

  Scenario: B012.2 A department's domain must be declared by its pack
    Given a workspace whose department "retail" uses domain "casino" of a pack that declares "retail"
    When its environments are loaded
    Then loading is refused naming the department "retail" and the domain "casino"

  Scenario: B012.2 A conforming pack loads one environment per department
    Given a workspace whose pack builds complete environments
    When its environments are loaded
    Then every department has an environment

  Scenario: B044.3 Processes are an optional capability of a pack
    Given an environment pack object with every member
    When it is checked for the optional Processes capability
    Then it has none, and is still a complete pack
    And a pack that also declares processes and labels gold calls has the capability
