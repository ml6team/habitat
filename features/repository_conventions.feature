Feature: The repository keeps its own rules
  Pure cores, no provider SDKs, exact pins and a supply-chain cooldown are
  checked, not hoped for. Design note 000.

  Scenario: B000.1 Cores stay pure
    When the import contracts of every project are checked
    Then no core module imports an IO module

  Scenario: B000.2 Apps do not import each other
    When the import contracts of every project are checked
    Then no app imports another app's package

  Scenario: B000.3 No provider SDKs
    When every project's imports are scanned
    Then none imports a provider SDK

  Scenario: B000.5 LiteLLM is pinned exactly and never to a compromised release
    When every lockfile is inspected
    Then every LiteLLM entry is one exact version with hashes
    And versions 1.82.7 and 1.82.8 appear nowhere

  Scenario: B000.6 Every project applies the cooldown
    When every project's pyproject.toml is inspected
    Then it sets exclude-newer
    And it requires Python 3.12

  Scenario: B000.7 Every HTTP app reports health and documents itself
    When each HTTP app is started in-process
    Then its health route answers with its name and version
    And it serves its OpenAPI document
