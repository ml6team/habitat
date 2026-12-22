-- Design note 159 §2a: schema `harness`, what the learning harness adds to an environment's
-- record database (B159.29). The tables are the note's. "Derived" means written in the same
-- transaction as the event it is computed from and rebuildable from the log, as in note 150 §3.

CREATE SCHEMA harness;

-- Which environment this database is. One row, written by db-init, never changed.
CREATE TABLE harness.scope (
  one         boolean PRIMARY KEY DEFAULT true CHECK (one),
  workspace   text NOT NULL,
  environment text NOT NULL
);

-- The partition of every unit of work. Assigned by control before any agent runs.
CREATE TABLE harness.partitions (
  subject_kind  text NOT NULL CHECK (subject_kind IN ('task', 'case')),  -- a task in the lab; a case in an export
  subject       text NOT NULL,
  department    text NOT NULL,                       -- a task's department; '' for a case, which is assigned whole
  part          text NOT NULL CHECK (part IN ('learning', 'held_out')),
  assigned_seq  bigint NOT NULL,
  uses          integer NOT NULL DEFAULT 0,          -- how often a held-out subject was measured on
  PRIMARY KEY (subject_kind, subject, department)
);

-- The index of interactions: one row per message or tool call. Written by the tracker's server.
--
-- Added to the note's table for B159.31 ("indexing it again adds nothing"): `ordinal`, the
-- row's place among its episode's interactions from 0 (its case's, when it has no episode),
-- and the unique key `interactions_once` over (run, case_id, episode, ordinal). A turn holds
-- several rows (a message and the tool calls after it), and an archive's turns carry no time
-- of their own, so neither `turn` nor `at` can be the key or the order.
CREATE TABLE harness.interactions (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  trace_id       text NOT NULL,                      -- the way to the full trace
  span_id        text,                               -- set when the interaction is one call
  run            text NOT NULL REFERENCES record.runs,
  case_id        text NOT NULL,
  episode        text,
  step           integer,
  turn           integer,
  ordinal        integer NOT NULL CHECK (ordinal >= 0),
  experiment     text,
  experiment_run integer,
  loop           integer,
  department     text,
  process        text,
  agent          text,
  kind           text NOT NULL CHECK (kind IN ('message', 'tool_call')),
  speaker        text NOT NULL CHECK (speaker IN ('customer', 'agent', 'person', 'tool')),
  tool           text,                               -- the tool called
  failed         boolean NOT NULL DEFAULT false,
  at             timestamptz NOT NULL,
  content        text NOT NULL,                      -- the message, or the call's arguments and result
  words          tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED,
  -- meaning: a vector column, added with search by meaning
  CONSTRAINT interactions_once UNIQUE NULLS NOT DISTINCT (run, case_id, episode, ordinal)
);
CREATE INDEX interactions_by_words ON harness.interactions USING gin (words);
CREATE INDEX interactions_by_place ON harness.interactions (experiment, experiment_run, loop, agent);
CREATE INDEX interactions_by_trace ON harness.interactions (trace_id);
CREATE INDEX interactions_by_tool  ON harness.interactions (tool, failed) WHERE kind = 'tool_call';

-- Derived: one start of the lab agent within an experiment.
CREATE TABLE harness.experiment_runs (
  experiment     text NOT NULL,
  experiment_run integer NOT NULL,
  strategy       integer NOT NULL,                   -- the version of the lab agent's strategy it ran on
  started_at     timestamptz NOT NULL,
  ended_at       timestamptz,
  ended_because  text,
  loops          integer NOT NULL DEFAULT 0,
  gain_points    double precision,                   -- verified, on held-out cases
  hours          double precision,
  tokens         bigint,
  PRIMARY KEY (experiment, experiment_run)
);

-- Derived: every move the lab agent chose, in order.
CREATE TABLE harness.moves (
  experiment     text NOT NULL,
  experiment_run integer NOT NULL,
  move           integer NOT NULL,
  tool           text NOT NULL,                      -- diagnose, review, plan, implement, trial, run_loop, ...
  reason         text NOT NULL,
  arguments      jsonb NOT NULL,
  result         text,                               -- the record it returned
  run            text NOT NULL REFERENCES record.runs,
  seq            bigint NOT NULL,                    -- the event it is derived from
  seconds        double precision,
  tokens         bigint,
  PRIMARY KEY (experiment, experiment_run, move)
);

-- Derived: diagnoses, reviews, plans, change sets and results.
CREATE TABLE harness.records (
  record         text PRIMARY KEY,                   -- its content's digest
  kind           text NOT NULL CHECK (kind IN ('diagnosis', 'review', 'plan', 'change_set', 'result')),
  experiment     text NOT NULL,
  experiment_run integer NOT NULL,
  loop           integer,
  answers        text[] NOT NULL DEFAULT '{}',       -- the records it answers: a plan its diagnoses, a result its change set
  department     text,
  agent          text,
  lever          text,                               -- model, context, harness, environment, process
  class_query    text,                               -- a diagnosis: the query that selects its cases
  verdict        text,                               -- a result: adopted, refused, reverted, and why
  body           jsonb NOT NULL,
  run            text NOT NULL REFERENCES record.runs,
  seq            bigint NOT NULL
);
CREATE INDEX records_by_kind ON harness.records (kind, experiment, experiment_run);

-- The memory banks. Append-only: an edit is a new version.
CREATE TABLE harness.memory (
  bank        text NOT NULL CHECK (bank IN ('agent', 'precedents', 'lab_agent')),
  entry       text NOT NULL,
  version     integer NOT NULL,
  about       jsonb NOT NULL,                        -- the agent, the class, the strategy it concerns
  content     text NOT NULL,
  words       tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED,
  written_by  text NOT NULL,
  written_at  timestamptz NOT NULL,
  from_record text REFERENCES harness.records,
  PRIMARY KEY (bank, entry, version)
);
CREATE VIEW harness.memory_current AS
  SELECT DISTINCT ON (bank, entry) * FROM harness.memory ORDER BY bank, entry, version DESC;

-- The partition a step is read in, which every view of 005_analysis.sql joins to (B159.24).
-- A step's partition is its task's in its department (the lab), or its case's (an export).
-- A played task's id may carry a persona after `~` (`14~pe48790f0` is task `14`); partitions
-- hold the base task, so a persona's variant of a held-out task is held out with it.
-- It fails closed: a step with no partition row, or with rows that disagree, has none and is
-- in neither schema of views.
CREATE VIEW harness.step_parts AS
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
  ) c ON c.subject = e.case_id;

-- A case is read in a partition when every step of it is. A case whose steps are in two
-- partitions, or one with a step in none, has no row of its own in either schema; its steps
-- are still read each in its own partition.
CREATE VIEW harness.case_parts AS
  SELECT run, case_id,
         CASE WHEN count(*) = count(part) AND min(part) = max(part) THEN min(part) END AS part
  FROM harness.step_parts GROUP BY run, case_id;
