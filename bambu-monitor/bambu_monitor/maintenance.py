"""Сроки обслуживания принтера: по дням, часам печати и кг филамента.

Интервалы — из вики Bambu Lab (A1 Maintenance Guidelines).
"""
import math
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    every_days: float | None = None
    every_hours: float | None = None
    every_kg: float | None = None
    how: str = ""
    source: str = ""


@dataclass(frozen=True)
class Usage:
    hours: float
    kg: float


@dataclass(frozen=True)
class Status:
    task_id: str
    ratio: float
    state: str
    driver: str
    left: str


def task_status(task: Task, last_done: datetime | None, now: datetime, usage: Usage) -> Status:
    days_ratio = -1.0
    hours_ratio = -1.0
    kg_ratio = -1.0

    # Days interval
    if task.every_days is not None:
        if last_done is None:
            days_ratio = 1.0
        else:
            days_used = (now - last_done).total_seconds() / 86400.0
            days_ratio = days_used / task.every_days

    # Hours interval
    if task.every_hours is not None:
        hours_ratio = usage.hours / task.every_hours

    # Kg interval
    if task.every_kg is not None:
        kg_ratio = usage.kg / task.every_kg

    # Determine driver and max ratio (order: days, hours, kg)
    max_ratio = -1.0
    driver = "none"
    if days_ratio != -1:
        max_ratio = days_ratio
        driver = "days"
    if hours_ratio != -1 and hours_ratio > max_ratio:
        max_ratio = hours_ratio
        driver = "hours"
    if kg_ratio != -1 and kg_ratio > max_ratio:
        max_ratio = kg_ratio
        driver = "kg"

    if driver == "none":
        max_ratio = 0.0

    # State
    if max_ratio < 0.8:
        state = "ok"
    elif max_ratio < 1.0:
        state = "soon"
    else:
        state = "due"

    # Left text
    left = ""
    if driver == "days":
        if last_done is None:
            left = "нет отметки о выполнении"
        else:
            days_used = (now - last_done).total_seconds() / 86400.0
            if max_ratio < 1.0:
                remaining = task.every_days - days_used
                left = f"осталось {math.floor(round(remaining, 6))} дн."
            else:
                overdue = days_used - task.every_days
                left = f"просрочено на {math.ceil(round(overdue, 6))} дн."
    elif driver == "hours":
        if max_ratio < 1.0:
            remaining = task.every_hours - usage.hours
            left = f"осталось {remaining:.1f} ч"
        else:
            overdue = usage.hours - task.every_hours
            left = f"просрочено на {overdue:.1f} ч"
    elif driver == "kg":
        if max_ratio < 1.0:
            remaining = task.every_kg - usage.kg
            left = f"осталось {remaining:.2f} кг"
        else:
            overdue = usage.kg - task.every_kg
            left = f"просрочено на {overdue:.2f} кг"

    return Status(
        task_id=task.id,
        ratio=max_ratio,
        state=state,
        driver=driver,
        left=left,
    )


def all_statuses(
    tasks: list[Task],
    last_done: dict[str, datetime],
    now: datetime,
    usage: dict[str, Usage],
) -> list[Status]:
    statuses = []
    for task in tasks:
        task_last_done = last_done.get(task.id)
        task_usage = usage.get(task.id, Usage(0.0, 0.0))
        statuses.append(task_status(task, task_last_done, now, task_usage))
    statuses.sort(key=lambda s: s.ratio, reverse=True)
    return statuses


DEFAULT_TASKS: list[Task] = [
    Task(
        id="x_rail",
        title="Чистка и смазка направляющей X (масло)",
        every_days=30,
        how="Пинцетом убрать нитки, протереть безворсовой тканью, капнуть масло, прогнать голову по всей длине.",
        source="https://wiki.bambulab.com/en/a1/maintenance/basic-maintenance",
    ),
    Task(
        id="y_rail",
        title="Чистка и смазка направляющих Y (масло)",
        every_days=30,
        how="Протереть обе направляющие, нанести масло (не густую смазку), прогнать стол вперёд-назад.",
        source="https://wiki.bambulab.com/en/a1/maintenance/basic-maintenance",
    ),
    Task(
        id="lead_screw",
        title="Смазка ходовых винтов Z (густая смазка)",
        every_days=90,
        how="Голову к очистителю сопла, густую смазку на рабочую зону обоих винтов, поднять и опустить ось X.",
        source="https://wiki.bambulab.com/en/a1/maintenance/basic-maintenance",
    ),
    Task(
        id="idlers",
        title="Масло в натяжные ролики X и Y",
        every_days=90,
        how="Капля масла между ремнём и роликом; для X снять очиститель и левую крышку, голову держать справа.",
        source="https://wiki.bambulab.com/en/a1/maintenance/basic-maintenance",
    ),
    Task(
        id="fans",
        title="Осмотр и чистка вентиляторов",
        every_days=7,
        how="Проверить каналы обдува детали и вентилятора хотэнда, убрать пыль и нитки.",
        source="https://wiki.bambulab.com/en/a1/maintenance/basic-maintenance",
    ),
    Task(
        id="hotend_clean",
        title="Чистка нагревательного блока хотэнда",
        every_days=30,
        how="Снять носок и хотэнд, протереть блок тряпкой со спиртом; носок надеть обратно.",
        source="https://wiki.bambulab.com/en/a1/maintenance/basic-maintenance",
    ),
    Task(
        id="nozzle_clean",
        title="Чистка сопла (холодная протяжка)",
        every_kg=5,
        how="Прогреть, прочистить иглой, сделать холодную протяжку PLA (230 °C → 70 °C).",
        source="https://wiki.bambulab.com/en/a1/maintenance/basic-maintenance",
    ),
    Task(
        id="extruder_gear",
        title="Чистка шестерён экструдера",
        every_kg=5,
        how="Снять прижимной блок, вычистить крошку пинцетом и грушей, при нужде вынуть узел шестерён.",
        source="https://wiki.bambulab.com/en/a1/maintenance/basic-maintenance",
    ),
    Task(
        id="cutter",
        title="Проверка ножа резака филамента",
        every_kg=3,
        how="Снять прижимной блок и осмотреть лезвие; тупое или со сколом — заменить.",
        source="https://wiki.bambulab.com/en/a1/maintenance/basic-maintenance",
    ),
    Task(
        id="ptfe",
        title="Замена PTFE-трубки",
        every_kg=6,
        how="Заменить PTFE-трубку 4×2,5 мм; трубки AMS lite — раз в 2 месяца.",
        source="https://wiki.bambulab.com/en/a1/maintenance/basic-maintenance",
    ),
    Task(
        id="plate_wash",
        title="Мойка текстурного PEI-стола средством для посуды",
        every_days=7,
        every_hours=40,
        how="Горячая вода + средство для посуды + губка, смыть, высушить; пальцами не трогать.",
        source="https://wiki.bambulab.com/en/filament-acc/acc/pei-plate-clean-guide",
    ),
    Task(
        id="bed_cable",
        title="Осмотр кабеля стола у основания",
        every_days=30,
        how="Осмотреть изгиб кабеля стола у разъёма: нет ли заломов и трещин изоляции.",
        source="https://blog.bambulab.com/a1-heatbed-cable-callback/",
    ),
]
