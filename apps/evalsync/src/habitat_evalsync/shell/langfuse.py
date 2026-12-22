"""Langfuse's public API, and the three commands over it (design note 080).

Spike 01 settled the calls: LLM connections, evaluators and evaluation rules by the public
API alone; v4 runs in events-only mode, so scores are read from `/api/public/v3/scores`.
Episodes are sent as OTLP JSON to Langfuse's OpenTelemetry endpoint.
"""

import sys
import time
from collections.abc import Callable
from typing import Any, cast

import httpx
from habitat_core.judging import JudgeAnswers, JudgeBatch, LangfuseTarget, PushResult
from pydantic import JsonValue

from habitat_evalsync.core.langfuse import (
    answers,
    complete,
    connection_body,
    connection_name,
    episode_spans,
    evaluator_body,
    evaluator_name,
    joined,
    rule_body,
    rule_name,
    sealed,
)

API = "/api/public"
PAGE_LIMIT = 100
MAX_PAGES = 50

Item = dict[str, JsonValue]


class LangfuseError(Exception):
    pass


class SealedRefusedError(Exception):
    """A request holding a sealed episode: refused before anything is sent (B080.1)."""


def _log(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


class LangfuseClient:
    def __init__(self, target: LangfuseTarget, client: httpx.Client | None = None) -> None:
        self._client = client or httpx.Client(timeout=httpx.Timeout(30, connect=10))
        self._base = target.url.rstrip("/")
        self._auth = (target.public_key, target.secret_key)

    def _call(self, method: str, path: str, body: JsonValue = None, **params: str) -> Any:
        response = self._client.request(
            method, f"{self._base}{API}{path}", auth=self._auth, json=body, params=params or None
        )
        if response.status_code >= 400:
            raise LangfuseError(
                f"{method} {path} failed ({response.status_code}): {response.text[:300]}"
            )
        return response.json() if response.content else None

    def _pages(self, path: str, **params: str) -> list[Item]:
        """Every item of a listing. Langfuse 4.48 pages these listings by cursor: `limit`, and
        `cursor` from the previous answer's meta while there is one (checked against the
        stack's Langfuse; a `page` parameter is refused)."""
        found: list[Item] = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            extra = {"cursor": cursor} if cursor else {}
            answer = cast(Item, self._call("GET", path, **params, **extra, limit=str(PAGE_LIMIT)))
            data = answer.get("data")
            items = (
                [cast(Item, d) for d in data if isinstance(d, dict)]
                if isinstance(data, list)
                else []
            )
            found.extend(items)
            meta = answer.get("meta")
            following = (
                meta.get("cursor") or meta.get("nextCursor") if isinstance(meta, dict) else None
            )
            if not items or not isinstance(following, str) or following == cursor:
                break
            cursor = following
        return found

    def put_connection(self, body: Item) -> None:
        self._call("PUT", "/llm-connections", body)

    def evaluators(self) -> list[Item]:
        return self._pages("/v2/evaluators")

    def create_evaluator(self, body: Item) -> Item:
        return cast(Item, self._call("POST", "/v2/evaluators", body))

    def rules(self) -> list[Item]:
        return self._pages("/v2/evaluation-rules")

    def create_rule(self, body: Item) -> Item:
        return cast(Item, self._call("POST", "/v2/evaluation-rules", body))

    def send(self, body: Item) -> None:
        self._call("POST", "/otel/v1/traces", body)

    def scores(self, name: str) -> list[Item]:
        return self._pages("/v3/scores", name=name, fields="subject,details")


def _target(batch: JudgeBatch) -> LangfuseTarget:
    if batch.langfuse is None:
        raise LangfuseError("the request names no Langfuse")
    return batch.langfuse


def push(batch: JudgeBatch, client: LangfuseClient) -> PushResult:
    """Connections, evaluators and rules for the request's rubrics; what exists is reused
    (B080.5)."""
    target = _target(batch)
    roles = sorted({r.judge for r in batch.rubrics.rubrics})
    for role in roles:
        key = target.judge_keys.get(role)
        if key is None:
            raise LangfuseError(f"no virtual key for {role}: run `habitat gateway render`")
        client.put_connection(connection_body(role, key, target.gateway_url))
    created: list[str] = []
    reused: list[str] = []
    evaluators = {str(e.get("name")): str(e.get("id")) for e in client.evaluators()}
    rules = {str(r.get("name")) for r in client.rules()}
    for rubric in batch.rubrics.rubrics:
        name = evaluator_name(rubric)
        if name in evaluators:
            reused.append(name)
        else:
            evaluators[name] = str(client.create_evaluator(evaluator_body(rubric)).get("id"))
            created.append(name)
        rule = rule_name(rubric)
        if rule in rules:
            reused.append(rule)
        else:
            client.create_rule(rule_body(rubric, evaluators[name]))
            created.append(rule)
    return PushResult(
        connections=tuple(connection_name(r) for r in roles),
        created=tuple(created),
        reused=tuple(reused),
    )


def _scores(batch: JudgeBatch, client: LangfuseClient) -> list[Item]:
    found: list[Item] = []
    for rubric in batch.rubrics.rubrics:
        found.extend(client.scores(evaluator_name(rubric)))
    return found


def pull(batch: JudgeBatch, client: LangfuseClient) -> JudgeAnswers:
    """The scores Langfuse holds for the request's episodes, without sending anything."""
    if sealed(batch):
        raise SealedRefusedError(f"sealed episodes are judged in the grader: {sealed(batch)}")
    return answers(batch, joined(batch, _scores(batch, client)), "no score in Langfuse yet")


def judge(
    batch: JudgeBatch,
    client: LangfuseClient,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    now_ns: Callable[[], int] = time.time_ns,
) -> JudgeAnswers:
    """Send each episode as one observation, then poll its scores until every rubric has one
    or the wait runs out (B080.3)."""
    refused = sealed(batch)
    if refused:
        raise SealedRefusedError(f"sealed episodes are judged in the grader: {', '.join(refused)}")
    target = _target(batch)
    if batch.views:
        client.send(episode_spans(batch.views, now_ns()))
    deadline = clock() + target.wait_seconds
    while True:
        found = joined(batch, _scores(batch, client))
        if complete(batch, found) or clock() >= deadline:
            break
        sleep(target.poll_seconds)
    _log(f"{len(found)} of {len(batch.views) * len(batch.rubrics.rubrics)} scores arrived")
    return answers(batch, found, f"not scored within {target.wait_seconds:g} s")
