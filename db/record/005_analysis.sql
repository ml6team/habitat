-- Design note 159 §2 and §2a: the dataset's contract as views (B159.29). Schema `analysis`
-- shows the learning partition and is all the reading role may select from; schema
-- `analysis_held_out` has the same seven views over the held-out partition, for control's
-- counting function and the measurer. The words are note 145 §2f's: department, process,
-- case, source. Nothing here names an example environment.
--
-- A row's partition (B159.24): a step's is `harness.step_parts` (its task in its department
-- in the lab, its case in an export); a case's is `harness.case_parts` (every step of it in
-- one partition); a span's or an interaction's is its step's, or its case's when it names no
-- episode. A row whose task or case has no partition row is in neither schema.

-- The experiment a run belongs to, and its loop. A run cited by several experiments (a
-- baseline version) is read under the first by name.
CREATE VIEW harness.run_place AS
  SELECT DISTINCT ON (run) run, experiment,
         CASE WHEN part = 'loop' THEN position END AS loop
  FROM record.experiment_runs ORDER BY run, experiment;

DO $do$
DECLARE
  target record;
BEGIN
  FOR target IN
    SELECT * FROM (VALUES ('analysis', 'learning'), ('analysis_held_out', 'held_out'))
      AS t(schema, part)
  LOOP
    EXECUTE format('CREATE SCHEMA %1$I', target.schema);

    -- steps: a case at one department or agent. One row per episode. `trace_id` is not a
    -- column of `record.episodes`: it is the trace of the step's first span, else note 150
    -- §4's rule (the first 32 hex characters of the SHA-256 of `<run>/<episode>`).
    -- `to_person` is the step's hand-over to a person (`CaseHandedOff`).
    EXECUTE format($view$
      CREATE VIEW %1$I.steps AS
      SELECT e.run, e.case_id, e.step, e.episode,
             coalesce(
               (SELECT s.trace_id FROM record.spans s
                 WHERE s.run = e.run AND s.episode = e.episode
                 ORDER BY s.start_time_unix_nano LIMIT 1),
               left(encode(sha256(convert_to(e.run || '/' || e.episode, 'UTF8')), 'hex'), 32)
             ) AS trace_id,
             e.department, e.agent, e.task, e.split, c.process, r.experiment, r.loop,
             e.started_at, e.ended_at,
             extract(epoch FROM e.ended_at - e.started_at)::double precision AS seconds,
             e.termination, e.outcome, e.located,
             EXISTS (
               SELECT FROM record.events h
                WHERE h.run = e.run AND h.type = 'CaseHandedOff'
                  AND h.payload ->> 'episode_id' = e.episode
             ) AS to_person
      FROM record.episodes e
      JOIN harness.step_parts p ON p.run = e.run AND p.episode = e.episode AND p.part = %2$L
      LEFT JOIN record.cases c ON c.run = e.run AND c.case_id = e.case_id
      LEFT JOIN harness.run_place r ON r.run = e.run
    $view$, target.schema, target.part);

    -- cases: one piece of work from its source to its outcome, with its process and its
    -- path through departments. A case without a verdict has no outcome, never a pass.
    EXECUTE format($view$
      CREATE VIEW %1$I.cases AS
      SELECT c.run, c.case_id, c.process, c.title, c.played_as, r.experiment, r.loop,
             c.opened_at, c.closed_at,
             extract(epoch FROM c.closed_at - c.opened_at)::double precision AS seconds,
             c.outcome, c.to_person, s.steps, s.departments, s.agents
      FROM record.cases c
      JOIN harness.case_parts p ON p.run = c.run AND p.case_id = c.case_id AND p.part = %2$L
      LEFT JOIN harness.run_place r ON r.run = c.run
      LEFT JOIN LATERAL (
        SELECT count(*)::integer AS steps,
               array_agg(e.department ORDER BY e.step) AS departments,
               array_agg(e.agent ORDER BY e.step) AS agents
        FROM record.episodes e WHERE e.run = c.run AND e.case_id = c.case_id
      ) s ON true
    $view$, target.schema, target.part);

    -- spans: one model call, tool call or hand-over, as OpenTelemetry defines it (note 150
    -- §4), with its parent, agent, times, tokens and content. `kind` is the record's `call`,
    -- or `handover` for a span marked `habitat.handover`; `inferred` says a loader worked
    -- the span out from nesting and timing (B159.37). `input` and `output` are the content
    -- of a model call or a tool call, taken from `attributes`.
    EXECUTE format($view$
      CREATE VIEW %1$I.spans AS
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
               WHEN 'model' THEN jsonb_path_query_first(s.attributes,
                 '$[*] ? (@.key == "gen_ai.input.messages").value.stringValue') #>> '{}'
               WHEN 'tool' THEN jsonb_path_query_first(s.attributes,
                 '$[*] ? (@.key == "gen_ai.tool.call.arguments").value.stringValue') #>> '{}'
             END AS input,
             CASE s.call
               WHEN 'model' THEN jsonb_path_query_first(s.attributes,
                 '$[*] ? (@.key == "gen_ai.output.messages").value.stringValue') #>> '{}'
               WHEN 'tool' THEN jsonb_path_query_first(s.attributes,
                 '$[*] ? (@.key == "gen_ai.tool.call.result").value.stringValue') #>> '{}'
             END AS output,
             s.attributes, s.events
      FROM record.spans s
      LEFT JOIN record.episodes e ON e.run = s.run AND e.episode = s.episode
      LEFT JOIN harness.step_parts sp ON sp.run = s.run AND sp.episode = s.episode
      LEFT JOIN harness.case_parts cp
        ON cp.run = s.run AND cp.case_id = s.case_id AND s.episode IS NULL
      WHERE coalesce(sp.part, cp.part) = %2$L
    $view$, target.schema, target.part);

    -- outcomes: a verdict on a case or a step, and who gave it. A graded step is a
    -- verifier's verdict (`EpisodeGraded`, with its located failure). A score of an export
    -- is an OpenTelemetry event `gen_ai.evaluation.result` on the span it scores, the
    -- case's root span for a score on the whole case; `given_by` is the event's
    -- `habitat.outcome.given_by` (a judge, a person or a signal).
    EXECUTE format($view$
      CREATE VIEW %1$I.outcomes AS
      SELECT s.run, s.case_id, s.step, s.episode, NULL::text AS span_id,
             'step'::text AS subject, 'grade'::text AS name, s.outcome AS verdict,
             NULL::double precision AS value, 'verifier'::text AS given_by,
             s.located AS detail, s.ended_at AS at
      FROM %1$I.steps s WHERE s.outcome IS NOT NULL
      UNION ALL
      SELECT s.run, s.case_id, s.step, s.episode, s.span_id,
             CASE WHEN s.episode IS NULL THEN 'case' ELSE 'step' END,
             jsonb_path_query_first(v.event -> 'attributes',
               '$[*] ? (@.key == "gen_ai.evaluation.name").value.stringValue') #>> '{}',
             jsonb_path_query_first(v.event -> 'attributes',
               '$[*] ? (@.key == "gen_ai.evaluation.score.label").value.stringValue') #>> '{}',
             (jsonb_path_query_first(v.event -> 'attributes',
               '$[*] ? (@.key == "gen_ai.evaluation.score.value").value.doubleValue')
               #>> '{}')::double precision,
             coalesce(jsonb_path_query_first(v.event -> 'attributes',
               '$[*] ? (@.key == "habitat.outcome.given_by").value.stringValue') #>> '{}',
               'signal'),
             jsonb_build_object('explanation', jsonb_path_query_first(v.event -> 'attributes',
               '$[*] ? (@.key == "gen_ai.evaluation.explanation").value.stringValue')),
             to_timestamp((v.event ->> 'timeUnixNano')::numeric / 1e9)
      FROM %1$I.spans s
      CROSS JOIN LATERAL jsonb_array_elements(s.events) AS v(event)
      WHERE v.event ->> 'name' = 'gen_ai.evaluation.result'
    $view$, target.schema);

    -- interactions: the index, one row per message or tool call, each with its trace id.
    EXECUTE format($view$
      CREATE VIEW %1$I.interactions AS
      SELECT i.id, i.trace_id, i.span_id, i.run, i.case_id, i.episode, i.step, i.turn,
             i.ordinal, i.experiment, i.experiment_run, i.loop, i.department, i.process,
             i.agent, i.kind, i.speaker, i.tool, i.failed, i.at, i.content, i.words
      FROM harness.interactions i
      LEFT JOIN harness.step_parts sp ON sp.run = i.run AND sp.episode = i.episode
      LEFT JOIN harness.case_parts cp
        ON cp.run = i.run AND cp.case_id = i.case_id AND i.episode IS NULL
      WHERE coalesce(sp.part, cp.part) = %2$L
    $view$, target.schema, target.part);

    -- organisation: agents, departments and processes. No table holds the organisation
    -- document yet, so this is what the partition's steps show, marked `observed`.
    EXECUTE format($view$
      CREATE VIEW %1$I.organisation AS
      SELECT s.department, s.agent, s.process,
             count(DISTINCT (s.run, s.case_id))::integer AS cases, 'observed'::text AS source
      FROM %1$I.steps s GROUP BY s.department, s.agent, s.process
    $view$, target.schema);

    -- changes: what was tried before, with its diagnosis and its verdict: the harness's
    -- records. They hold no case's rows, so both schemas show the same.
    EXECUTE format($view$
      CREATE VIEW %1$I.changes AS
      SELECT r.record, r.kind, r.experiment, r.experiment_run, r.loop, r.answers,
             r.department, r.agent, r.lever, r.class_query, r.verdict, r.body
      FROM harness.records r
    $view$, target.schema);
  END LOOP;
END
$do$;
