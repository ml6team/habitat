-- Design note 159 §2a: what each role may do in `harness` and the two schemas of views
-- (B159.20). The roles' names arrive as psql variables, which db-init passes to every file:
--
--   psql --set control=<role> --set reader=<role> --set measurer=<role> --set tracker=<role>
--
-- They are group roles without a login; an environment's own login roles are their members.
-- A group's settings do not reach its members, so nothing is set on a role here: the reading
-- servers set the search path, read-only and the statement timeout in every transaction.
--
-- Everything belongs to the administrator, so no role can change a definition, and the views
-- read `record` and `harness` as their owner: a role needs no grant on a table to read a view.

-- Control: what it may on `record` (003_grants.sql), and the harness's rows it derives.
GRANT USAGE ON SCHEMA harness, analysis, analysis_held_out TO :"control";
GRANT SELECT ON ALL TABLES IN SCHEMA harness, analysis, analysis_held_out TO :"control";
-- Derived tables: rebuilt from the log, as `record`'s derived tables are.
GRANT INSERT, UPDATE, DELETE ON
  harness.experiment_runs, harness.moves, harness.records
  TO :"control";
-- An export's loader may index at control's address: control appends to the index, and
-- changes or removes nothing in it.
GRANT INSERT ON harness.interactions TO :"control";
-- A partition is assigned once and never moved (B159.30); only its count of uses changes.
GRANT INSERT ON harness.partitions TO :"control";
GRANT UPDATE (uses) ON harness.partitions TO :"control";

-- The reader (the `interactions` and `traces` servers): the learning partition's views and
-- nothing else.
GRANT USAGE ON SCHEMA analysis TO :"reader";
GRANT SELECT ON ALL TABLES IN SCHEMA analysis TO :"reader";

-- The measurer (the `metrics` server): reads everything, held-out cases included, and writes
-- nothing. The server returns aggregates only (B159.26).
GRANT USAGE ON SCHEMA record, harness, analysis, analysis_held_out TO :"measurer";
GRANT SELECT ON ALL TABLES IN SCHEMA record, harness, analysis, analysis_held_out
  TO :"measurer";

-- The tracker (the `memory` server): appends to the index and the memory banks, and reads
-- the banks' current entries.
GRANT USAGE ON SCHEMA harness TO :"tracker";
GRANT INSERT ON harness.interactions, harness.memory TO :"tracker";
-- Indexing again adds nothing (B159.31): `ON CONFLICT` on `interactions_once` reads its key.
GRANT SELECT (run, case_id, episode, ordinal) ON harness.interactions TO :"tracker";
GRANT SELECT ON harness.memory_current TO :"tracker";
-- The index is filled from each graded episode's archive (`habitat-dataset index`, B159.31):
-- the tracker reads the episodes, their archives, their cases, their tool spans and where
-- their run sits in an experiment. It is the server's code that reads them, never an agent's
-- query: the `memory` server of step 3 offers no SELECT.
GRANT USAGE ON SCHEMA record TO :"tracker";
GRANT SELECT ON record.episodes, record.archives, record.cases, record.spans TO :"tracker";
GRANT SELECT ON harness.run_place TO :"tracker";

-- No role may update or delete in `harness.interactions` or `harness.memory`, as none may in
-- `record.events`: no grant above gives it, and none is given here.
