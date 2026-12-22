Feature: Exporters are helpers beside Habitat, not part of it
  Instructions or scripts for a platform's one-time export may ship in `exporters/`. No app,
  package, image or service of Habitat imports, runs or depends on them, so a broken exporter
  breaks no part of Habitat. Design note 163 §7a.

  Scenario: B163.33 Nothing of Habitat imports, copies or runs the exporters
    Given the repository
    Then no app or package imports anything under exporters/
    And no Dockerfile copies exporters/ and no compose service names it
    And every Python project's import contracts forbid the exporters
    And no test of an app or package reads a file under exporters/
