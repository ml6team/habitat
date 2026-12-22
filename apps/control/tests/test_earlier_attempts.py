"""Design note 138, amended 25 Oct 2026 (6), B138.31: control's line for an earlier attempt
names the pattern its analysis addressed, so the next attempt of the layer can address another
(the learn service reads `loop <n>, <layer> attempt <k> (<surface>): pattern: <p>; aim: `)."""

from habitat_core.events import AttemptProposed
from habitat_core.lab_types import Analysis, LabConfig
from habitat_core.phases import LoopRecord

from habitat_control.shell.lab_phases import earlier_lines

START = LabConfig(context="sha256:" + "0" * 64)


def proposed(attempt: int, analysis: Analysis | None, refused: str = "") -> AttemptProposed:
    return AttemptProposed(
        step=attempt,
        layer="prompt",
        attempt=attempt,
        surface="playbook",
        analysis=analysis,
        parent=START,
        candidate=None if refused else START,
        refused=refused,
    )


def test_an_earlier_attempts_line_names_its_pattern_then_its_aim() -> None:
    analysis = Analysis(
        pattern="DB/wrong_write/exchange_delivered_order_items",
        surface="playbook",
        aim="verify the order first",
    )
    record = LoopRecord(
        loop=2,
        run="exp-x-layers-s1",
        phase="prompt",
        finished=None,
        attempts=(proposed(1, analysis), proposed(2, None, refused="the analysis: cut off")),
    )
    first, second = earlier_lines((record,))
    assert first.startswith(
        "loop 2, prompt attempt 1 (playbook): pattern: "
        "DB/wrong_write/exchange_delivered_order_items; aim: verify the order first; "
    )
    assert second.startswith("loop 2, prompt attempt 2 (playbook): aim: none recorded; ")
    assert "pattern:" not in second
