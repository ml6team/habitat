Feature: The stack's database roles, db-init, the ingest token and the record pipeline
  Postgres holds three databases, each reached by one role over a network of its own; a
  one-shot db-init alone holds the administrator's password; the collector delivers open spans
  to control's ingest with a token only those two mount. Checked against the parsed compose
  file, the collector's configuration and the schema files: no Docker engine needed. Design
  note 150 §2, §4 and §7.

  Scenario: B150.6 Only Postgres and db-init hold the administrator's password
    When the compose file is read
    Then the secret "postgres-password" is mounted by "postgres" and "db-init" and by no other service
    And "control" mounts its own role's password and the ingest token, and no other database secret
    And no service's environment carries a database password

  Scenario: B150.6 The sealed zone's and the gateway's database networks hold two services each
    When the compose file is read
    Then the network "sealed-db" is internal and holds "postgres" and "grader" only
    And the network "gateway-db" is internal and holds "postgres" and "agentgateway" only
    And "control" is on neither

  Scenario: B150.6 Control's grants name no more than insert and select on the immutable tables
    When the schema files of the record are read
    Then "habitat_control" is granted only SELECT and INSERT on "events", "job_events", "archives", "artefacts" and "spans"
    And no schema file grants it ALL, TRUNCATE, REFERENCES, TRIGGER or the ownership of a table
    And the spans table has the constraint "no_sealed_span"

  Scenario: Note 150 §2 db-init runs once before control, on the pinned Postgres image, and control's address carries no password
    When the compose file is read
    Then "db-init" runs "/db/init.sh" on the image "postgres" is pinned to, mounts "./db" read-only and does not restart
    And "control" starts only after "db-init" completed successfully
    And control's database address names its environment's control role and record database, with no password in it
    And the store setting defaults to "postgres" (B150.48, 20 Nov 2026)

  Scenario: B150.1 The record pipeline filters sealed and outbound spans and fails closed
    When the collector's configuration is read
    Then the pipeline "traces/record" runs the filter "filter/record" before its exporter and after the batch processor
    And that filter drops a span that carries "habitat.sealed" whatever its value, and the gateway's outbound span
    And that filter's error mode is "propagate"
    And the pipeline "traces" to the trace store is still unfiltered

  Scenario: B159.23 The record pipeline drops a span that names no environment
    When the collector's configuration is read
    Then the filter "filter/record" drops a span without "habitat.environment"
    And that filter's error mode is "propagate"
    And the pipelines to the trace store and the usage stream do not run that filter

  Scenario: B159.23 No app is given an address to export spans to, so every span comes through the gateway
    When the compose file is read
    Then no service but the gateway's is given an OpenTelemetry exporter's address

  Scenario: B150.4 The collector delivers to control's ingest as JSON with the token of a secret file
    When the collector's configuration is read
    Then the exporter "otlphttp/record" sends JSON to "http://control:8080/ingest/v1/traces" with a bearer token read from "/run/secrets/ingest-token"
    And it retries without limit and has no file storage
    And the compose file mounts the secret "ingest-token" in "otel-collector" and "control" and nowhere else
    And "make secrets" creates every secret file the compose file names

  Scenario: Note 150 §8 The replay collector's filter and exporter are the stack's own
    When the collector's configuration is read
    Then the replay configuration's sealed filter, record filter and record exporter equal the stack's
    And its only pipeline is the record's, with the same processors in the same order
    And it writes to no file
