"""Design note 132 §9 (B132.8): a round validates on train tasks outside its minibatches."""

from habitat_core.learning import LearnTask

from habitat_control.core.rounds import round_tasks

TRAIN = [("retail", str(i)) for i in range(1, 21)]
VALIDATION = [("retail", "7"), ("retail", "67"), ("retail", "89")]
ITEMS = tuple(LearnTask(department=d, task_id=t, split="train") for d, t in TRAIN)


def test_no_panel_task_is_in_a_train_validation_draw() -> None:
    _, selected = round_tasks(TRAIN, VALIDATION, ITEMS, 6, seed=3, split="train")
    assert len(selected) == 6
    assert all(t.split == "train" for t in selected)
    assert not {t.task_id for t in selected} & {t for _, t in VALIDATION}


def test_the_validation_tasks_leave_the_minibatch_items() -> None:
    items, selected = round_tasks(TRAIN, VALIDATION, ITEMS, 6, seed=3, split="train")
    assert len(items) == len(ITEMS) - 6
    assert not {t.task_id for t in items} & {t.task_id for t in selected}


def test_the_draw_is_seeded() -> None:
    first = round_tasks(TRAIN, VALIDATION, ITEMS, 6, seed=3, split="train")
    assert first == round_tasks(TRAIN, VALIDATION, ITEMS, 6, seed=3, split="train")
    assert first != round_tasks(TRAIN, VALIDATION, ITEMS, 6, seed=4, split="train")


def test_the_validation_split_is_as_before() -> None:
    items, selected = round_tasks(TRAIN, VALIDATION, ITEMS, 2, seed=3)
    assert items == ITEMS
    assert {t.split for t in selected} == {"validation"}
    assert len(selected) == 2
