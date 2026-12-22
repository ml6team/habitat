-- Design note 150 §2: what control's role may do in the experiment record. The tables belong
-- to the administrator, so `habitat_control` can change no table's definition; immutable
-- tables are immutable by grant (B150.6).

GRANT USAGE ON SCHEMA record TO habitat_control;
GRANT SELECT ON record.schema_versions TO habitat_control;

-- Immutable: insert and select, nothing else.
GRANT SELECT, INSERT ON
  record.events, record.job_events, record.archives, record.artefacts, record.spans
  TO habitat_control;

-- Written once: insert and select.
GRANT SELECT, INSERT ON
  record.usage_records, record.reports, record.round_records, record.job_output
  TO habitat_control;

-- A head moves; it is never removed.
GRANT SELECT, INSERT, UPDATE ON record.runs, record.job_head TO habitat_control;

-- Derived tables and the working state: rebuilt, renewed, released.
GRANT SELECT, INSERT, UPDATE, DELETE ON
  record.experiment_runs, record.episodes, record.cases, record.jobs,
  record.leases, record.meter_works
  TO habitat_control;

GRANT SELECT ON record.model_calls TO habitat_control;

-- Retention drops whole months of spans and nothing else (002_span_partitions.sql).
GRANT EXECUTE ON FUNCTION record.drop_span_months(timestamptz) TO habitat_control;
