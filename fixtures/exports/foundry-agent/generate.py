# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""A synthetic Application Insights export of a Foundry multi-agent workflow (design note 163,
step 5's acceptance test).

    uv run --script fixtures/exports/foundry-agent/generate.py

It writes, beside itself, what a Log Analytics data export rule writes to a storage account:
one container per table (`am-AppRequests`, `am-AppDependencies`, `am-AppGenAIContent`), blobs
by the hour and minute of `TimeGenerated`, each `PT05M.json` holding one JSON object per line.

Everything is invented: no deployment, customer or model exists behind it. An order desk
workflow (`invoke_workflow`) runs two agents (`invoke_agent` triage, then orders), each with
model calls and tool calls (`execute_tool`). Since 30 Sep 2026 the seven sensitive GenAI
attributes keep their keys in `Properties` with a pointer for a value, and their content is in
`AppGenAIContent`, joined by `SpanId` and `TraceId`.

Written against, retrieved 14 Dec 2026:
- https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/appgenaicontent
- https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/appdependencies
- https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/apprequests
- https://learn.microsoft.com/en-us/azure/azure-monitor/logs/logs-data-export
- https://learn.microsoft.com/en-us/azure/foundry/observability/how-to/traces-sensitive-content
- https://learn.microsoft.com/en-us/azure/foundry/observability/concepts/trace-agent-concept

Assumptions, where the documentation does not say:
- The exported JSON's field names are the tables' column names, with their casing, and `Type`
  names the table. The blob path drops the `WorkspaceResourceId=/subscriptions/...` prefix.
- A root request's `ParentId` is its `OperationId`; a span's `ParentId` is its parent's `Id`.
- The pointer left in `Properties` is the text `[AppGenAIContent]`.
- `chat <model>` spans are dependencies (the agent page names no `chat` span; the GenAI
  conventions do). `DependencyType` is `GenAI`. `Properties` values are strings.
- Evaluation results are left out: the pages read do not say which table they land in.

The same seed writes the same files, byte for byte.
"""

import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).parent
SEED = 163
TRACES = 12
POINTER = "[AppGenAIContent]"
RESOURCE = (
    "/subscriptions/00000000-0000-0000-0000-000000000000/resourcegroups/example"
    "/providers/microsoft.insights/components/order-desk"
)
TENANT = "00000000-0000-0000-0000-000000000001"
START = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
MODEL = "desk-mini-1"
REQUESTS = [
    ("Where is my order 4471? It was due yesterday.", "lookup_order", None),
    ("Please cancel order 5520, I ordered the wrong size.", "lookup_order", "cancel_order"),
    ("I was charged twice for order 6013.", "lookup_order", "refund_payment"),
    ("Can I change the delivery address for order 7302?", "lookup_order", None),
]


def hexid(rng: random.Random, n: int) -> str:
    return "".join(rng.choice("0123456789abcdef") for _ in range(n))


def at(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def text(role: str, content: str) -> dict[str, object]:
    return {"role": role, "parts": [{"type": "text", "content": content}]}


def common(table: str, moment: datetime) -> dict[str, object]:
    return {"TenantId": TENANT, "TimeGenerated": at(moment), "Type": table,
            "_ResourceId": RESOURCE, "SourceSystem": "Azure"}  # fmt: skip


def telemetry(rng: random.Random, table: str, moment: datetime, **fields: object) -> dict:
    return {
        **common(table, moment), "AppRoleName": "order-desk", "AppRoleInstance": "desk-0",
        "AppVersion": "1.4.0", "ClientType": "PC", "IKey": "00000000-0000-0000-0000-00000000000a",
        "ItemCount": 1, "Measurements": {}, "SDKVersion": "otel-python:1.38.0",
        "ResourceGUID": "00000000-0000-0000-0000-00000000000b", **fields,
    }  # fmt: skip


def build() -> dict[str, list[tuple[datetime, dict]]]:
    rng = random.Random(SEED)
    tables: dict[str, list[tuple[datetime, dict]]] = {
        "AppRequests": [], "AppDependencies": [], "AppGenAIContent": [],
    }  # fmt: skip
    for n in range(TRACES):
        trace = hexid(rng, 32)
        conversation = f"thread_{hexid(rng, 12)}"
        asked, lookup, action = REQUESTS[n % len(REQUESTS)]
        order = asked.split("order ")[1][:4]
        began = START + timedelta(minutes=7 * n, seconds=rng.randint(0, 50))
        moment = began
        root = hexid(rng, 16)

        def span(name: str, parent: str, ms: float, properties: dict, ok: bool = True) -> str:
            nonlocal moment
            spanid = hexid(rng, 16)
            moment = moment + timedelta(milliseconds=rng.randint(20, 120))
            tables["AppDependencies"].append((moment, telemetry(
                rng, "AppDependencies", moment, Id=spanid, ParentId=parent, OperationId=trace,
                OperationName="invoke_workflow order-desk", Name=name, DependencyType="GenAI",
                Target=properties.get("gen_ai.request.model") or "order-desk", Data=name,
                DurationMs=ms, Success=ok, ResultCode="0" if ok else "500",
                Properties={"gen_ai.conversation.id": conversation, **properties},
            )))  # fmt: skip
            return spanid

        def content(spanid: str, parent: str, agent: str, **fields: object) -> None:
            tables["AppGenAIContent"].append((moment, {
                **common("AppGenAIContent", moment), "Id": hexid(rng, 32), "SpanId": spanid,
                "ParentSpanId": parent, "TraceId": trace, "AgentName": agent,
                "AgentId": f"asst_{agent}", "ServiceName": "order-desk", "RoleName": "order-desk",
                "Attributes": {}, **fields,
            }))  # fmt: skip

        def agent(name: str, said: str, answer: str, tools: list[tuple[str, dict, dict, bool]]):
            invoked = span(f"invoke_agent {name}", root, 900.0 + rng.randint(0, 900), {
                "gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": name,
                "gen_ai.agent.id": f"asst_{name}", "gen_ai.tool.definitions": POINTER,
            })  # fmt: skip
            content(invoked, root, name, ToolDefinitions=json.dumps(
                [{"type": "function", "name": t[0]} for t in tools]))  # fmt: skip
            history = [text("user", said)]
            for tool, arguments, result, ok in tools:
                chat = span(f"chat {MODEL}", invoked, 400.0 + rng.randint(0, 600), {
                    "gen_ai.operation.name": "chat", "gen_ai.request.model": MODEL,
                    "gen_ai.response.model": MODEL, "gen_ai.response.id": f"resp_{hexid(rng, 10)}",
                    "gen_ai.usage.input_tokens": str(rng.randint(250, 520)),
                    "gen_ai.usage.output_tokens": str(rng.randint(12, 40)),
                    "gen_ai.input.messages": POINTER, "gen_ai.output.messages": POINTER,
                    "gen_ai.system_instructions": POINTER,
                })  # fmt: skip
                call = f"call_{hexid(rng, 8)}"
                asked_for = {"role": "assistant", "parts": [
                    {"type": "tool_call", "id": call, "name": tool, "arguments": arguments}]}
                content(chat, invoked, name, ModelName=MODEL,
                        SystemInstructions=json.dumps([{"type": "text", "content": f"You are the {name} agent of an order desk."}]),
                        InputMessages=json.dumps(history), OutputMessages=json.dumps([asked_for]))  # fmt: skip
                used = span(f"execute_tool {tool}", invoked, 80.0 + rng.randint(0, 300), {
                    "gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": tool,
                    "gen_ai.tool.call.id": call, "gen_ai.tool.call.arguments": POINTER,
                    **({"gen_ai.tool.call.result": POINTER} if ok else
                       {"error.type": "payment_declined"}),
                }, ok=ok)  # fmt: skip
                content(used, invoked, name, ToolCallArguments=json.dumps(arguments),
                        **({"ToolCallResult": json.dumps(result)} if ok else {}))  # fmt: skip
                history = [*history, asked_for, {"role": "tool", "parts": [
                    {"type": "tool_call_response", "id": call, "response": result}]}]
            final = span(f"chat {MODEL}", invoked, 500.0 + rng.randint(0, 500), {
                "gen_ai.operation.name": "chat", "gen_ai.request.model": MODEL,
                "gen_ai.response.model": MODEL, "gen_ai.response.id": f"resp_{hexid(rng, 10)}",
                "gen_ai.usage.input_tokens": str(rng.randint(300, 700)),
                "gen_ai.usage.output_tokens": str(rng.randint(20, 60)),
                "gen_ai.input.messages": POINTER, "gen_ai.output.messages": POINTER,
            })  # fmt: skip
            content(final, invoked, name, ModelName=MODEL, InputMessages=json.dumps(history),
                    OutputMessages=json.dumps([text("assistant", answer)]))  # fmt: skip

        agent("triage", asked, "Passing you to our orders colleague.", [])
        found = {"order": order, "status": rng.choice(["shipped", "packed", "delayed"])}
        tools = [(lookup, {"order": order}, found, True)]
        failed = action == "refund_payment" and n % 3 == 2
        if action:
            tools.append((action, {"order": order}, {"order": order, "done": True}, not failed))
        answer = (
            "I could not complete that just now; a colleague will follow up."
            if failed else f"Order {order} is {found['status']}; that is done for you."
        )
        agent("orders", asked, answer, tools)
        tables["AppRequests"].append((began, telemetry(
            rng, "AppRequests", began, Id=root, ParentId=trace, OperationId=trace,
            OperationName="invoke_workflow order-desk", Name="invoke_workflow order-desk",
            Url="https://order-desk.example/invoke", Source="", ResultCode="200",
            DurationMs=(moment - began).total_seconds() * 1000 + 50, Success=not failed,
            Properties={"gen_ai.operation.name": "invoke_workflow",
                        "gen_ai.conversation.id": conversation},
        )))  # fmt: skip
    return tables


def write() -> None:
    for table, rows in build().items():
        blobs: dict[Path, list[str]] = {}
        for moment, row in sorted(rows, key=lambda r: (r[0], json.dumps(r[1], sort_keys=True))):
            five = moment.minute - moment.minute % 5
            path = HERE / f"am-{table}" / f"y={moment:%Y}/m={moment:%m}/d={moment:%d}/h={moment:%H}/m={five:02d}/PT05M.json"
            blobs.setdefault(path, []).append(json.dumps(row, sort_keys=True))
        for path, lines in blobs.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    write()
