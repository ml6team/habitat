"""Design note 099: the stub plays a model option's larger model as `stub-agent-flash`, the
agent persona under another name, priced as the larger model; offline an option changes the
cost, not the outcome."""

from habitat_stub.core.calibration import CallRecord, Read, apply, calibrate, uncalibrated
from habitat_stub.core.script import Timing, default_script

from .conftest import prompts
from .stubs import Sleeper, app_for, post

DSPY = prompts("dspy_prompts.json")


def test_the_larger_model_is_the_agent_persona_under_another_name() -> None:
    script = default_script(Timing(low=0.001, high=0.001))
    assert script.models["stub-agent-flash"] == script.models["stub-agent"]
    app = app_for(script, Sleeper())
    replies = [
        post(app, {"model": model, "messages": DSPY["resolve_step1"], "temperature": 0})
        for model in ("stub-agent", "stub-agent-flash")
    ]
    assert [r.status_code for r in replies] == [200, 200]
    contents = [r.json()["choices"][0]["message"]["content"] for r in replies]
    assert contents[0] == contents[1]


def test_a_calibration_gives_the_larger_model_the_agent_roles_samples() -> None:
    records = tuple(
        CallRecord(role="agent.ava.resolve", status=200, seconds=0.5 + i, output_tokens=40 + i)
        for i in range(4)
    )
    calibration = calibrate(Read(records=records), recorded="2026-10-10", profile="fast")
    script = apply(default_script(), calibration)
    assert script.models["stub-agent-flash"].samples == script.models["stub-agent"].samples
    assert len(script.models["stub-agent-flash"].samples) == 4
    assert "stub-agent-flash" not in uncalibrated(script, calibration)
