import math
from datetime import datetime, timedelta

from bambu_monitor.maintenance import (
    DEFAULT_TASKS,
    Status,
    Task,
    Usage,
    all_statuses,
    task_status,
)


def test_ok_soon_due_days():
    task = Task(id="test", title="Test", every_days=30)
    now = datetime(2025, 1, 31)
    # ok: 10 days elapsed -> ratio 10/30 ≈ 0.333
    last_done_ok = now - timedelta(days=10)
    status = task_status(task, last_done_ok, now, Usage(0, 0))
    assert status.state == "ok"
    assert math.isclose(status.ratio, 10 / 30)

    # soon: 25 days elapsed -> ratio 25/30 ≈ 0.833
    last_done_soon = now - timedelta(days=25)
    status = task_status(task, last_done_soon, now, Usage(0, 0))
    assert status.state == "soon"
    assert math.isclose(status.ratio, 25 / 30)

    # due: 31 days elapsed -> ratio 31/30 > 1.0
    last_done_due = now - timedelta(days=31)
    status = task_status(task, last_done_due, now, Usage(0, 0))
    assert status.state == "due"
    assert math.isclose(status.ratio, 31 / 30)


def test_kg_driver_beats_days():
    task = Task(id="test", title="Test", every_days=30, every_kg=5)
    now = datetime(2025, 1, 31)
    last_done = now - timedelta(days=29)  # days ratio = 29/30 ≈ 0.967
    usage = Usage(0, 4.9)  # kg ratio = 4.9/5 = 0.98
    status = task_status(task, last_done, now, usage)
    assert status.driver == "kg"
    assert math.isclose(status.ratio, 0.98)


def test_last_done_none_days():
    task = Task(id="test", title="Test", every_days=30)
    now = datetime(2025, 1, 31)
    status = task_status(task, None, now, Usage(0, 0))
    assert status.state == "due"
    assert status.ratio == 1.0
    assert status.left == "нет отметки о выполнении"


def test_only_kg_interval_last_done_none():
    task = Task(id="test", title="Test", every_kg=5)
    now = datetime(2025, 1, 31)
    usage = Usage(0, 6)
    status = task_status(task, None, now, usage)
    assert status.state == "due"
    assert status.driver == "kg"
    assert math.isclose(status.ratio, 6 / 5)


def test_text_formats():
    # "осталось 5 дн." -> 25 of 30 days elapsed
    task = Task(id="test", title="Test", every_days=30)
    now = datetime(2025, 1, 31)
    last_done = now - timedelta(days=25)
    status = task_status(task, last_done, now, Usage(0, 0))
    assert status.left == "осталось 5 дн."

    # "просрочено на 2.0 ч"
    task2 = Task(id="test2", title="Test2", every_hours=10)
    now2 = datetime(2025, 1, 31)
    usage2 = Usage(12, 0)
    status2 = task_status(task2, last_done, now2, usage2)
    assert status2.left == "просрочено на 2.0 ч"

    # "осталось 0.40 кг"
    task3 = Task(id="test3", title="Test3", every_kg=5)
    now3 = datetime(2025, 1, 31)
    usage3 = Usage(0, 4.6)
    status3 = task_status(task3, last_done, now3, usage3)
    assert status3.left == "осталось 0.40 кг"


def test_all_statuses_sorting_and_missing_usage():
    task1 = Task(id="t1", title="T1", every_days=10)
    task2 = Task(id="t2", title="T2", every_days=20)
    now = datetime(2025, 1, 31)
    last_done = {
        "t1": now - timedelta(days=12),  # ratio 1.2
        "t2": now - timedelta(days=10),  # ratio 0.5
    }
    usage = {"t1": Usage(0, 0)}  # t2 missing -> Usage(0,0)
    statuses = all_statuses([task1, task2], last_done, now, usage)
    assert len(statuses) == 2
    assert statuses[0].task_id == "t1"
    assert statuses[1].task_id == "t2"


def test_default_tasks_ids_unique_and_count():
    ids = [t.id for t in DEFAULT_TASKS]
    assert len(ids) == len(set(ids))
    assert len(ids) == 12
