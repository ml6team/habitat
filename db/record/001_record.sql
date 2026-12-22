-- The experiment record (design note 150 §3): database `habitat`, schema `record`.
-- Applied once by db-init (db/init.sh), which made the schema and `record.schema_versions`.
-- "Derived" means: written by the same transaction as the row it is computed from, and
-- rebuildable from that row alone by `habitat db rebuild`.

-- One row per event log. The head is the lock every append takes.
CREATE TABLE record.runs (
  run         text PRIMARY KEY,
  head_seq    bigint NOT NULL DEFAULT -1,           -- seq of the last envelope
  head_hash   text   NOT NULL DEFAULT repeat('0', 64),
  started_at  timestamptz,                          -- derived: first envelope's time
  last_at     timestamptz                           -- derived: last envelope's time
);

-- The event log. Immutable.
CREATE TABLE record.events (
  run         text   NOT NULL REFERENCES record.runs,
  seq         bigint NOT NULL CHECK (seq >= 0),
  at          timestamptz NOT NULL,
  actor_kind  text   NOT NULL,
  actor_id    text   NOT NULL,
  type        text   NOT NULL,                      -- the payload's type
  prev        text   NOT NULL,
  hash        text   NOT NULL,
  line        text   NOT NULL,                      -- the canonical envelope: the export's line, byte for byte
  payload     jsonb  NOT NULL,                      -- derived from line, for asking
  PRIMARY KEY (run, seq)
);
CREATE INDEX events_by_type ON record.events (type, run, seq);

-- Derived: which runs make an experiment, in order.
CREATE TABLE record.experiment_runs (
  experiment  text NOT NULL,
  run         text NOT NULL REFERENCES record.runs,
  part        text NOT NULL CHECK (part IN ('baseline', 'loop', 'proof', 'other')),
  position    integer NOT NULL,                     -- a loop's number; a baseline's version; else order of start
  PRIMARY KEY (experiment, run)
);

-- Derived: one row per episode started.
CREATE TABLE record.episodes (
  run         text NOT NULL REFERENCES record.runs,
  episode     text NOT NULL,
  case_id     text NOT NULL,
  step        integer NOT NULL,
  session_id  text,
  agent       text NOT NULL,
  department  text NOT NULL,
  task        text NOT NULL,
  split       text NOT NULL,
  journey     text,
  title       text,
  started_seq bigint NOT NULL,
  started_at  timestamptz NOT NULL,
  ended_seq   bigint,
  ended_at    timestamptz,
  termination text,
  graded_seq  bigint,
  outcome     text,                                 -- pass, fail, tamper, ungradable
  located     jsonb,                                -- the grader's located failure: kind, tool, action
  archive     text,                                 -- the archive's digest
  PRIMARY KEY (run, episode)
);
CREATE UNIQUE INDEX episodes_by_session ON record.episodes (session_id) WHERE session_id IS NOT NULL;
CREATE INDEX episodes_by_case  ON record.episodes (run, case_id, step);
CREATE INDEX episodes_by_agent ON record.episodes (agent, started_at DESC);

-- Derived: one row per case.
CREATE TABLE record.cases (
  run         text NOT NULL REFERENCES record.runs,
  case_id     text NOT NULL,
  process     text,                                 -- the process (a journey's template); null for a lone episode
  journey     text,
  title       text,
  played_as   text,                                 -- baseline, start, after, repeat, checkpoint, proof; null otherwise
  opened_seq  bigint NOT NULL,
  opened_at   timestamptz NOT NULL,
  closed_at   timestamptz,
  outcome     text,                                 -- right, wrong, not_verified; null while open
  to_person   boolean NOT NULL DEFAULT false,
  PRIMARY KEY (run, case_id)
);
CREATE INDEX cases_by_time ON record.cases (closed_at DESC);

-- Episode archives, by digest. Immutable.
CREATE TABLE record.archives (
  digest      text PRIMARY KEY CHECK (digest ~ '^sha256:[0-9a-f]{64}$'),
  body        text NOT NULL,                        -- canonical JSON; its SHA-256 is the digest
  bytes       integer NOT NULL,
  stored_at   timestamptz NOT NULL DEFAULT now()
);

-- Artefacts, by id. Immutable.
CREATE TABLE record.artefacts (
  artefact    text PRIMARY KEY CHECK (artefact ~ '^sha256:[0-9a-f]{64}$'),
  kind        text NOT NULL,
  level       smallint NOT NULL,
  content     text NOT NULL,
  stored_at   timestamptz NOT NULL DEFAULT now()
);

-- Open spans, one row per OpenTelemetry span. Immutable. No sealed span can be inserted.
CREATE TABLE record.spans (
  -- the span as OpenTelemetry defines it, nothing renamed
  trace_id            text NOT NULL,                -- 32 hex
  span_id             text NOT NULL,                -- 16 hex
  parent_span_id      text,
  trace_state         text NOT NULL DEFAULT '',
  flags               integer,
  name                text NOT NULL,
  kind                smallint NOT NULL,
  start_time_unix_nano bigint NOT NULL,
  end_time_unix_nano  bigint NOT NULL,
  status_code         smallint NOT NULL DEFAULT 0,
  status_message      text NOT NULL DEFAULT '',
  attributes          jsonb NOT NULL,               -- the OTLP JSON key-value list, as received
  events              jsonb NOT NULL DEFAULT '[]',
  links               jsonb NOT NULL DEFAULT '[]',
  resource            jsonb NOT NULL,               -- the resource's attributes and schema address
  scope               jsonb NOT NULL,               -- the scope's name, version and attributes
  -- derived from the columns above
  started_at          timestamptz NOT NULL,
  run                 text,
  work                text,                         -- the meter's work
  episode             text,
  case_id             text,
  role                text,
  call                text NOT NULL CHECK (call IN ('model', 'tool', 'other', 'episode')),
  model               text,
  tool                text,
  http_status         integer,
  failed              boolean NOT NULL DEFAULT false,
  input_tokens        bigint,
  cached_input_tokens bigint,
  output_tokens       bigint,
  reasoning_tokens    bigint,
  received_at         timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (trace_id, span_id, started_at),
  CONSTRAINT no_sealed_span CHECK (NOT attributes @> '[{"key": "habitat.sealed"}]')
) PARTITION BY RANGE (started_at);
ALTER TABLE record.spans ALTER COLUMN attributes SET COMPRESSION lz4;
CREATE INDEX spans_by_episode ON record.spans (run, episode, start_time_unix_nano);
CREATE INDEX spans_by_work    ON record.spans (run, work, started_at) WHERE call = 'model';
-- One partition a month through 2028 and a default partition: 002_span_partitions.sql.

-- What the meter reads: a model call without its payload.
CREATE VIEW record.model_calls AS
  SELECT span_id, run, work, episode, role, model, http_status, failed,
         start_time_unix_nano, end_time_unix_nano,
         input_tokens, cached_input_tokens, output_tokens, reasoning_tokens
  FROM record.spans WHERE call = 'model';

-- The meter's own state: what it admitted and what it knows of each piece of work.
CREATE TABLE record.meter_works (
  run           text NOT NULL REFERENCES record.runs,
  work          text NOT NULL,
  episode       text NOT NULL DEFAULT '',
  state         text NOT NULL CHECK (state IN ('running', 'finished', 'failed')),
  estimate_usd  double precision NOT NULL,
  archive_usd   double precision,
  archive_calls jsonb,
  learner_usd   double precision,
  admitted_at   timestamptz NOT NULL,
  ended_at      timestamptz,
  PRIMARY KEY (run, work, episode)
);

-- The meter's records of runs older than the trace record. Imported, never written again.
CREATE TABLE record.usage_records (
  run         text NOT NULL REFERENCES record.runs,
  n           integer NOT NULL,
  line        text NOT NULL,
  PRIMARY KEY (run, n)
);

-- The scheduler's log. Immutable. One chain, so one head row.
CREATE TABLE record.job_head (
  one         boolean PRIMARY KEY DEFAULT true CHECK (one),
  head_seq    bigint NOT NULL DEFAULT -1,
  head_hash   text   NOT NULL DEFAULT repeat('0', 64)
);
CREATE TABLE record.job_events (
  seq         bigint PRIMARY KEY CHECK (seq >= 0),
  at          timestamptz NOT NULL,
  actor_kind  text NOT NULL,
  actor_id    text NOT NULL,
  type        text NOT NULL,
  job         text NOT NULL,
  prev        text NOT NULL,
  hash        text NOT NULL,
  line        text NOT NULL,
  payload     jsonb NOT NULL
);
CREATE INDEX job_events_by_job ON record.job_events (job, seq);

-- Derived: a job's state, which is what an orchestrator claims from.
CREATE TABLE record.jobs (
  job           text PRIMARY KEY,
  kind          text NOT NULL,
  run           text NOT NULL,
  state         text NOT NULL,                      -- queued, running, paused, succeeded, failed, interrupted, cancelled
  attempt       integer NOT NULL DEFAULT 0,
  priority      integer NOT NULL DEFAULT 0,
  needs         text[] NOT NULL DEFAULT '{}',
  claims        text[] NOT NULL DEFAULT '{}',
  claimed_by    text,
  claimed_until timestamptz,
  submitted_at  timestamptz NOT NULL,
  finished_at   timestamptz
);
CREATE INDEX jobs_to_claim ON record.jobs (priority DESC, submitted_at) WHERE state = 'queued';

-- A job's output, line by line.
CREATE TABLE record.job_output (
  job         text NOT NULL,
  attempt     integer NOT NULL,
  n           integer NOT NULL,
  at          timestamptz NOT NULL,
  text        text NOT NULL,
  PRIMARY KEY (job, attempt, n)
);

-- Who may write what now. Replaces every lock file.
CREATE TABLE record.leases (
  name        text PRIMARY KEY,                     -- run:<run>, baseline:<condition>, measure
  holder      text NOT NULL,
  until       timestamptz NOT NULL
);

-- Written-once outputs: a lab report, a chain's report, a verification map.
CREATE TABLE record.reports (
  scope       text NOT NULL,                        -- a run, or chain:<experiment>
  kind        text NOT NULL,                        -- lab, chain, verification-map
  format      text NOT NULL CHECK (format IN ('json', 'md')),
  body        text NOT NULL,
  made_at     timestamptz NOT NULL,
  PRIMARY KEY (scope, kind, format)
);

-- Control's ledger of a round's episodes, which a retried round replays from.
CREATE TABLE record.round_records (
  run         text NOT NULL REFERENCES record.runs,
  round       text NOT NULL,
  n           integer NOT NULL,
  line        text NOT NULL,
  PRIMARY KEY (run, round, n)
);
