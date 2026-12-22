Feature: Only the intake role reaches the intake
  Staged sources hold every case before partitions exist. The roles of the harness's
  servers have nothing on `intake`, and the intake role has nothing on `record`, `harness` or
  `analysis`. Design note 163 §7, note 159 §2a.

  @docker
  Scenario Outline: B163.12 The harness's roles may not select from the intake
    When the role "<role>" selects from intake.records
    Then the database refuses it

    Examples:
      | role     |
      | reader   |
      | measurer |
      | tracker  |

  @docker
  Scenario: B163.12 The intake role may not read the record, the harness or the analysis
    When the role "intake" selects from record.spans, harness.partitions and analysis.cases
    Then the database refuses each

  @docker
  Scenario: The intake role reads sources and records and saves adapters, and nothing else in intake
    When the role "intake" selects from intake.sources and intake.records and saves an adapter
    Then each is allowed
    And it may not insert into intake.records or intake.loads
