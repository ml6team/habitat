Feature: Sources are staged in the intake and loaded as runs
  A person stages a one-time export's files into the environment's database; five readers
  read them. A load is declared in a spec, written as a run through approved adapters, with
  ids minted from its key. A later load supersedes an earlier one of its spec, and a case keeps
  its partition in every load. Design note 163 §4 and §8.

  Scenario: B163.15 A file in a format outside the five is refused at staging, naming it
    Given an export directory holding a file "traces.pb"
    When it is staged
    Then staging refuses it naming the format of "traces.pb"
    And nothing is staged

  Scenario: The five readers read their formats
    Given one file in each of the formats jsonl, json with records at "rows", csv, parquet and otlp-json
    When each is read
    Then each gives its records with their pointers
    And the csv values stay strings and the parquet values keep their types

  Scenario: A .json file of one object per line is read as JSON lines
    Given a file "PT05M.json" holding two JSON objects, one per line, as Azure Monitor's data export writes them
    When it is read
    Then it gives two records, "PT05M.json#0" and "PT05M.json#1"

  @docker
  Scenario: B163.17 The support desk loads through the shipped langfuse adapter
    Given the synthetic support-desk export staged as "support-desk"
    And the load spec "support-desk" naming it through the shipped adapter "langfuse"
    When it is loaded
    Then the contract's views hold every case of the export across the two partitions
    And the steps are in the departments the spec declares
    And the outcomes hold the export's scores with who gave each, and a case without one has no outcome
    And the hand-overs are spans marked inferred
    And every stored span carries habitat.load, habitat.adapter and habitat.source.record

  @docker
  Scenario: B163.18 Loading the same spec, sources and adapters again adds nothing
    Given the synthetic support-desk export loaded through the spec "support-desk"
    When it is loaded again
    Then nothing is added
    And the load's run is the same

  @docker
  Scenario: B163.19 A load with a new adapter version supersedes the earlier one in the views
    Given the synthetic support-desk export loaded through the spec "support-desk" with langfuse version 1
    When the spec is loaded with a second version of the adapter that names its spans differently
    Then the views hold the second load's spans and none of the first's
    And the first load's spans are still in the record
    And the first load is marked superseded by the second

  @docker
  Scenario: B163.20 A case keeps its partition and only new cases are drawn
    Given the first half of the support-desk traces loaded through the spec "support-desk"
    When the spec is loaded again over all its traces
    Then every case of the first load keeps its partition
    And only the cases new in the second load were drawn

  @docker
  Scenario: B163.21 An OTLP/JSON file of GenAI spans loads through otel-genai alone
    Given an OTLP/JSON file of two traces of GenAI-convention spans and a LogsData file of their evaluations, staged
    And a load spec naming it through the shipped adapter "otel-genai"
    When it is loaded
    Then its spans are in the views
    And each invoke_agent span is a step
    And its evaluations are outcomes

  @docker
  Scenario: B163.13 A load whose group exceeds a limit ends failed and the views show none of it
    Given a staged source with a group over the records limit
    And an approved adapter for it named in a load spec
    When it is loaded
    Then the load ends failed naming the group's key
    And the analysis views show none of its rows
