-- Design note 163 §4, §8 and §9: the intake. A one-time export's files are staged here as
-- records before any adapter runs, since Postgres is the only place data lives (note 150's
-- amendment of 20 Nov 2026). Every adapter version tried is kept by its content; a load is a
-- run of `record`, listed here with its key, its state and what superseded it.
--
-- The roles' names arrive as psql variables, as in 006_harness_grants.sql, with one more:
--
--   psql --set intake=<role>
--
-- `intake` is the `adapters` server's role: it reads what is staged and saves adapter
-- versions and their reports, and reaches nothing of `record`, `harness` or the views. No
-- other role but control's is granted anything here, so the reader, the measurer and the
-- tracker cannot select from `intake` (B163.12).

CREATE SCHEMA intake;

CREATE TABLE intake.sources (
  source     text PRIMARY KEY CHECK (source ~ '^[a-z0-9][a-z0-9._-]{0,80}$'),
  digest     text NOT NULL,                    -- of the files' names and bytes
  files      jsonb NOT NULL,                   -- each file: name, bytes, format, records
  staged_at  timestamptz NOT NULL,
  staged_by  text NOT NULL
);

CREATE TABLE intake.records (
  source     text NOT NULL REFERENCES intake.sources ON DELETE CASCADE,
  file       text NOT NULL,
  ordinal    bigint NOT NULL CHECK (ordinal >= 0),
  format     text NOT NULL CHECK (format IN ('jsonl', 'json', 'csv', 'parquet', 'otlp-json')),
  record     jsonb NOT NULL,
  PRIMARY KEY (source, file, ordinal)
);

-- Every version tried, by content: what is approved is the bytes that load (§8). A changed
-- adapter is a new version (B163.10): a name and version hold one digest.
CREATE TABLE intake.adapters (
  digest     text PRIMARY KEY CHECK (digest ~ '^sha256:[0-9a-f]{64}$'),
  adapter    text NOT NULL CHECK (adapter ~ '^[a-z][a-z0-9-]{0,62}$'),
  version    integer NOT NULL CHECK (version > 0),
  files      jsonb NOT NULL,                   -- path to text
  saved_at   timestamptz NOT NULL,
  saved_by   text NOT NULL,
  UNIQUE (adapter, version)
);

-- A try's report, kept by its digest, so a proposal names the report a person reviews.
CREATE TABLE intake.reports (
  digest     text PRIMARY KEY CHECK (digest ~ '^sha256:[0-9a-f]{64}$'),
  adapter    text NOT NULL REFERENCES intake.adapters,
  source     text REFERENCES intake.sources ON DELETE SET NULL,
  report     jsonb NOT NULL,
  made_at    timestamptz NOT NULL,
  made_by    text NOT NULL
);

CREATE TABLE intake.loads (
  run           text PRIMARY KEY REFERENCES record.runs,
  load          text NOT NULL,                 -- the load spec's name
  key           text NOT NULL UNIQUE,          -- §8: settings, sources' and adapters' digests
  state         text NOT NULL CHECK (state IN ('loading', 'complete', 'failed')),
  superseded_by text REFERENCES intake.loads,
  spec          jsonb NOT NULL,
  report        jsonb,
  reason        text,                          -- why a load failed
  started_at    timestamptz NOT NULL,
  ended_at      timestamptz,
  CHECK (superseded_by IS NULL OR state = 'complete')
);
CREATE INDEX loads_by_spec ON intake.loads (load, started_at);

-- A load's rows are read only while it is complete and nothing supersedes it (§8): the
-- partitions of steps, and through them of cases, spans, interactions and outcomes, leave
-- out every other load's rows. They stay in `record`, which is append-only. A run that is no
-- load (the lab's) is read as before.
CREATE OR REPLACE VIEW harness.step_parts AS
  SELECT e.run, e.episode, e.case_id,
         CASE
           WHEN c.parts > 1 THEN NULL
           WHEN t.part IS NULL THEN c.part
           WHEN c.part IS NULL OR c.part = t.part THEN t.part
         END AS part
  FROM record.episodes e
  LEFT JOIN harness.partitions t
    ON t.subject_kind = 'task' AND t.subject = split_part(e.task, '~', 1)
   AND t.department = e.department
  LEFT JOIN (
    SELECT subject, min(part) AS part, count(DISTINCT part) AS parts
    FROM harness.partitions WHERE subject_kind = 'case' GROUP BY subject
  ) c ON c.subject = e.case_id
  WHERE NOT EXISTS (
    SELECT FROM intake.loads l
     WHERE l.run = e.run AND (l.state <> 'complete' OR l.superseded_by IS NOT NULL)
  );

-- The plain JSON of an `AnyValue`: what an adapter gave before it was encoded.
CREATE FUNCTION harness.any_plain(value jsonb) RETURNS jsonb
  LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $fn$
DECLARE
  found jsonb;
BEGIN
  IF value IS NULL THEN
    RETURN NULL;
  ELSIF value ? 'kvlistValue' THEN
    SELECT coalesce(jsonb_object_agg(kv ->> 'key', harness.any_plain(kv -> 'value')), '{}')
      INTO found FROM jsonb_array_elements(value -> 'kvlistValue' -> 'values') AS a(kv);
    RETURN found;
  ELSIF value ? 'arrayValue' THEN
    SELECT coalesce(jsonb_agg(harness.any_plain(v) ORDER BY n), '[]')
      INTO found
      FROM jsonb_array_elements(value -> 'arrayValue' -> 'values') WITH ORDINALITY AS a(v, n);
    RETURN found;
  ELSIF value ? 'intValue' THEN
    RETURN to_jsonb((value ->> 'intValue')::numeric);
  ELSE
    SELECT v INTO found FROM jsonb_each(value) AS e(k, v) LIMIT 1;
    RETURN found;
  END IF;
END
$fn$;

-- An OTLP JSON `AnyValue` as text: a string as it is, any other value as its JSON (note 163
-- §2: messages may be structured values or, in older forms, JSON text).
CREATE FUNCTION harness.any_text(value jsonb) RETURNS text
  LANGUAGE sql IMMUTABLE PARALLEL SAFE
  RETURN CASE
    WHEN value IS NULL THEN NULL
    WHEN value ? 'stringValue' THEN value ->> 'stringValue'
    WHEN value ? 'kvlistValue' OR value ? 'arrayValue' THEN harness.any_plain(value)::text
    ELSE (SELECT v #>> '{}' FROM jsonb_each(value) AS e(k, v) LIMIT 1)
  END;

-- The spans view again, with the same columns and one more at its end: `provider`, read from
-- `gen_ai.provider.name`, else the older `gen_ai.system` (B163.23). `input` and `output` read
-- a message or a tool's payload whether it is text or a structured value.
DO $do$
DECLARE
  target record;
BEGIN
  FOR target IN
    SELECT * FROM (VALUES ('analysis', 'learning'), ('analysis_held_out', 'held_out'))
      AS t(schema, part)
  LOOP
    EXECUTE format($view$
      CREATE OR REPLACE VIEW %1$I.spans AS
      SELECT s.trace_id, s.span_id, s.parent_span_id, s.run, s.case_id, s.episode,
             e.step, e.department, e.agent, s.role,
             CASE WHEN s.attributes @> '[{"key": "habitat.handover"}]' THEN 'handover'
                  ELSE s.call END AS kind,
             s.attributes @> '[{"key": "habitat.inferred", "value": {"boolValue": true}}]'
               AS inferred,
             s.name, s.model, s.tool, s.failed, s.http_status, s.started_at,
             to_timestamp(s.end_time_unix_nano / 1e9) AS ended_at,
             ((s.end_time_unix_nano - s.start_time_unix_nano) / 1e9)::double precision
               AS seconds,
             s.input_tokens, s.cached_input_tokens, s.output_tokens, s.reasoning_tokens,
             CASE s.call
               WHEN 'model' THEN harness.any_text(jsonb_path_query_first(s.attributes,
                 '$[*] ? (@.key == "gen_ai.input.messages").value'))
               WHEN 'tool' THEN harness.any_text(jsonb_path_query_first(s.attributes,
                 '$[*] ? (@.key == "gen_ai.tool.call.arguments").value'))
             END AS input,
             CASE s.call
               WHEN 'model' THEN harness.any_text(jsonb_path_query_first(s.attributes,
                 '$[*] ? (@.key == "gen_ai.output.messages").value'))
               WHEN 'tool' THEN harness.any_text(jsonb_path_query_first(s.attributes,
                 '$[*] ? (@.key == "gen_ai.tool.call.result").value'))
             END AS output,
             s.attributes, s.events,
             coalesce(
               jsonb_path_query_first(s.attributes,
                 '$[*] ? (@.key == "gen_ai.provider.name").value.stringValue') #>> '{}',
               jsonb_path_query_first(s.attributes,
                 '$[*] ? (@.key == "gen_ai.system").value.stringValue') #>> '{}'
             ) AS provider
      FROM record.spans s
      LEFT JOIN record.episodes e ON e.run = s.run AND e.episode = s.episode
      LEFT JOIN harness.step_parts sp ON sp.run = s.run AND sp.episode = s.episode
      LEFT JOIN harness.case_parts cp
        ON cp.run = s.run AND cp.case_id = s.case_id AND s.episode IS NULL
      WHERE coalesce(sp.part, cp.part) = %2$L
    $view$, target.schema, target.part);
  END LOOP;
END
$do$;

-- Control: stages sources, writes loads and supersedes them, reads what the server saved.
GRANT USAGE ON SCHEMA intake TO :"control";
GRANT SELECT, INSERT, DELETE ON intake.sources, intake.records TO :"control";
GRANT SELECT ON intake.adapters, intake.reports TO :"control";
GRANT SELECT, INSERT ON intake.loads TO :"control";
GRANT UPDATE (state, superseded_by, report, reason, ended_at) ON intake.loads TO :"control";

-- The intake (the `adapters` server): reads what is staged and the loads, saves adapter
-- versions and their reports. It stages nothing and loads nothing.
GRANT USAGE ON SCHEMA intake TO :"intake";
GRANT SELECT ON intake.sources, intake.records, intake.loads TO :"intake";
GRANT SELECT, INSERT ON intake.adapters, intake.reports TO :"intake";
