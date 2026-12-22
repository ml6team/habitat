"use client";

// Agent (design note 147 §5): what this agent is now, and how it got here. Left, its card:
// the figure as on the map, what it is doing, its lines. Right: the headline over its last
// cases, its changes, where it still fails, and what it is told as it stands.
import { useMemo } from "react";
import { agentHref, agentPath, agentsPath } from "../address";
import {
  type AgentDetail,
  type AgentsView,
  agentLoopHomeOf,
  agentPageOf,
  landingOf,
  type VersionView,
} from "../agent";
import { isFinal } from "../loops";
import { rowOf } from "../per-loop";
import { Frame, Pending } from "./Frame";
import { Figure, LoopNav, MarksStrip } from "./parts";
import { type FrameData, LIVE_MS, useJson, within } from "./use-frame";

/** One version of the agent (note 153 §4). */
function Version({ version, marked }: { readonly version: VersionView; readonly marked: boolean }) {
  return (
    <li
      className={`wb-version${version.current ? " now" : ""}${marked ? " picked" : ""}`}
      data-version={version.n}
      data-loop={version.loop ?? undefined}
      data-current={version.current}
    >
      <h4>{version.title}</h4>
      {version.changes.map((change) => (
        <p key={change}>{change}</p>
      ))}
      {version.evidence.map((clause) => (
        <p key={clause} className="wb-small">
          {clause}
        </p>
      ))}
      {version.added.length > 0 || version.removed.length > 0 ? (
        <details>
          <summary>
            What it is told: {version.added.length} {version.added.length === 1 ? "line" : "lines"}{" "}
            added, {version.removed.length} removed
          </summary>
          <ul className="wb-diff">
            {version.added.map((line) => (
              <li key={`+${line}`} className="add">
                + {line}
              </li>
            ))}
            {version.removed.map((line) => (
              <li key={`-${line}`} className="rem">
                − {line}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      {version.visits ? <p data-testid="visits">{version.visits}</p> : null}
      {version.tried.length > 0 ? (
        <details>
          <summary>Tried and refused while it stood: {version.tried.length}</summary>
          <ul>
            {version.tried.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </details>
      ) : null}
    </li>
  );
}

/** The agents a page lists: those with a department, by their visits or the environment's
 * declaration; a person's seat in the roster is no agent. */
function placed(view: AgentsView, data: FrameData): AgentsView {
  const declared = new Set(data.environment.departments.flatMap((d) => d.agents));
  return {
    ...view,
    agents: view.agents.filter((a) => a.department !== "" || declared.has(a.agent)),
  };
}

/** Every agent by department, each with its version now (B153.11); for the baseline
 * condition, each as declared. */
function Landing({ data, intro }: { readonly data: FrameData; readonly intro: string | null }) {
  const { names, experimentId, query, live } = data;
  const read = useJson<AgentsView>(agentsPath(experimentId), live ? LIVE_MS : null).read;
  const view = useMemo(
    () =>
      read.status === "ready"
        ? landingOf(
            placed(read.value, data),
            names,
            query.experiment,
            query.loop === "baseline",
            (agent) =>
              data.environment.departments.find((d) => d.agents.includes(agent))?.id ?? null,
          )
        : null,
    [read, names, query.experiment, query.loop, data],
  );
  if (view === null) return <Pending read={read} what="the agents" />;
  return (
    <div className="wb-stack" data-ready data-testid="agents">
      <header className="wb-lead">
        <div>
          <h1 data-testid="headline">{view.headline}</h1>
          {intro ? <p>{intro}</p> : null}
        </div>
      </header>
      {view.groups.map((group) => (
        <section key={group.department} className="wb-agents" data-department={group.department}>
          <h2>{group.department}</h2>
          <ul>
            {group.rows.map((row) => (
              <li key={row.agent} data-agent={row.agent}>
                <a {...within(row.href)}>
                  <Figure
                    id={row.agent}
                    environment={data.environment}
                    atlas={data.atlas}
                    scale={2}
                  />
                  <b>{row.name}</b>
                  <span className="v" data-testid="version">
                    {row.version}
                  </span>
                  <span className="l">{row.latest}</span>
                  <span className="n">{row.visits}</span>
                </a>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

/** A learning loop's home (B153.12): its agent's version at the start and at the end, each
 * step in words, the other agents unchanged. */
function LoopHome({ data }: { readonly data: FrameData }) {
  const { names, experimentId, experiment, query, live } = data;
  const read = useJson<AgentsView>(agentsPath(experimentId), live ? LIVE_MS : null).read;
  const row = rowOf(experiment, query.loop);
  const home = useMemo(
    () =>
      row
        ? agentLoopHomeOf(
            row,
            experiment?.loops ?? [],
            read.status === "ready" ? placed(read.value, data) : null,
            names,
          )
        : null,
    [row, experiment, read, names, data],
  );
  if (home === null) return <Pending read={read} what="the loop" />;
  return (
    <div className="wb-stack" data-ready data-testid="agent-loop">
      <header className="wb-lead">
        <div>
          <h1 data-testid="headline">{home.headline}</h1>
          {home.sub ? <p>{home.sub}</p> : null}
        </div>
      </header>
      <section className="wb-steps" data-testid="steps">
        <h2>Each step</h2>
        {home.steps.length === 0 ? (
          <p className="wb-note">The loop has not recorded its steps yet.</p>
        ) : (
          <ol>
            {home.steps.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        )}
        <p>
          <a {...within(agentHref(home.agent, query.experiment))}>
            See {row?.agent_name || names.agent(home.agent)}'s versions
          </a>
        </p>
      </section>
      {home.others ? <p className="wb-small">{home.others}</p> : null}
    </div>
  );
}

function Agent({ data }: { readonly data: FrameData }) {
  const { names, experimentId, query, live } = data;
  const agent = query.agent;
  const read = useJson<AgentDetail>(
    agent ? agentPath(agent, experimentId) : null,
    live ? LIVE_MS : null,
  ).read;
  const view = useMemo(
    () => (read.status === "ready" ? agentPageOf(read.value, names, query.experiment) : null),
    [read, names, query.experiment],
  );
  if (agent === null) return null;
  if (view === null) return <Pending read={read} what="the agent" />;
  const bar = 220;
  return (
    <div className="wb-two agent" data-ready data-agent={view.agent}>
      <aside className="wb-card" data-testid="card">
        <Figure id={view.agent} environment={data.environment} atlas={data.atlas} scale={6} />
        <h2 className="wb-name">{view.name}</h2>
        <p className="wb-role">
          <span className="wb-tag">Agent</span> {view.role}
        </p>
        <p className="wb-now" data-testid="now" data-state={view.now?.state ?? "none"}>
          {view.now ? (
            <>
              {view.now.words}.{" "}
              {view.now.traceHref ? <a href={view.now.traceHref}>Open its trace</a> : null}
            </>
          ) : (
            "No run is live."
          )}
        </p>
        <dl>
          {view.lines.map((line) => (
            <div key={line.label} data-line={line.label}>
              <dt>{line.label}</dt>
              <dd>
                {line.detail.length > 0 ? (
                  <details>
                    <summary>{line.value}</summary>
                    <ul>
                      {line.detail.map((item) => (
                        <li key={item}>{item}</li>
                      ))}
                    </ul>
                  </details>
                ) : (
                  line.value
                )}
              </dd>
            </div>
          ))}
        </dl>
        <a href={view.mapHref}>Show on the map</a>
      </aside>

      <section className="wb-detail">
        <header className="wb-lead">
          <div>
            <h1 data-testid="headline">{view.headline}</h1>
            {view.sub ? <p>{view.sub}</p> : null}
          </div>
        </header>

        <div className="wb-cols">
          <div data-testid="versions">
            <h3>{view.name}'s versions</h3>
            <ol className="wb-versionlist">
              {view.versions.map((version) => (
                <Version
                  key={version.n}
                  version={version}
                  marked={typeof query.loop === "number" && version.loop === query.loop}
                />
              ))}
            </ol>
          </div>
          <div>
            <section data-testid="failures" data-failed={view.failed}>
              <h3>Where it still fails</h3>
              {view.failures.length === 0 ? (
                <p className="wb-small">No failed {names.vocabulary.case} is recorded for it.</p>
              ) : (
                <ul className="wb-fails">
                  {view.failures.map((failure) => (
                    <li key={failure.label} data-count={failure.count}>
                      <span>{failure.label}</span>
                      <i style={{ width: Math.max(6, Math.round(failure.share * bar)) }} />
                      <b>{failure.count}</b>
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <section data-testid="last-cases">
              <h3>{view.last.heading}</h3>
              <MarksStrip cells={view.last.cells} />
              <p className="wb-small">
                <a href={view.last.casesHref}>See these {names.vocabulary.cases}</a>, each with its
                trace
              </p>
            </section>
          </div>
        </div>

        <section className="wb-told" data-testid="told">
          <h3>What {view.name} is told, as it stands</h3>
          {view.told.length === 0 ? (
            <p className="wb-small">Its instructions are not recorded.</p>
          ) : (
            <ol>
              {view.told.map((line) => (
                <li key={line.n} className={line.added ? "new" : ""} data-new={line.added !== null}>
                  <span className="n">{line.n}</span>
                  <span>
                    {line.text}
                    {line.added ? <em className="wb-chip new">{line.added}</em> : null}
                  </span>
                </li>
              ))}
            </ol>
          )}
        </section>
      </section>
    </div>
  );
}

/** The page for what the address names (note 153 §3): an agent; else a learning loop's home;
 * else the landing page, as declared for the baseline condition and as now for the final
 * checkpoint. Never a page that waits for an agent nobody named (B153.17). */
function Agents({ data }: { readonly data: FrameData }) {
  const { query, experiment } = data;
  const row = rowOf(experiment, query.loop);
  const body = query.agent ? (
    <Agent data={data} />
  ) : row && !isFinal(row) && row.agent ? (
    <LoopHome data={data} />
  ) : (
    <Landing
      data={data}
      intro={
        row && isFinal(row)
          ? "The final checkpoint: every agent as the learning loops left it."
          : query.loop === "baseline"
            ? "The baseline condition: what each agent was before any learning loop."
            : null
      }
    />
  );
  return (
    <>
      <LoopNav options={data.loops} value={query.loop} />
      {body}
    </>
  );
}

export function AgentPage() {
  return <Frame current="agent">{(data) => <Agents data={data} />}</Frame>;
}
