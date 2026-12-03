"""Datová definice 6 kol + bonusového kola pro hru Toboggan Jump."""

from __future__ import annotations

from dataclasses import dataclass
import math

import config


@dataclass(frozen=True, slots=True)
class LevelSpec:
    """Parametry jednoho kola Toboggan Jump."""

    index: int
    code: str
    title: str
    hoop_x: float
    hoop_y: float
    hoop_radius: int
    min_power: float
    max_power: float
    optimal_power: float
    flaming: bool
    is_bonus: bool
    base_points: int
    intro_text: str
    success_text: str

    @property
    def window_width(self) -> float:
        """Šířka platného okna síly pro průlet obručí."""
        return self.max_power - self.min_power


def _compute_hoop_y(hoop_x: float, optimal_power: float) -> float:
    """Spočítá výšku středu obruče tak, aby optimální síla vedla středem obruče."""
    speed = config.MIN_LAUNCH_SPEED + optimal_power * (
        config.MAX_LAUNCH_SPEED - config.MIN_LAUNCH_SPEED
    )
    angle_rad = math.radians(config.LAUNCH_ANGLE_DEG)
    vx = speed * math.cos(angle_rad)
    vy = -speed * math.sin(angle_rad)
    dx = hoop_x - config.RAMP_LIP_X
    t = dx / vx
    return round(config.RAMP_LIP_Y + vy * t + 0.5 * config.GRAVITY * t * t, 1)


def _make_level(
    *,
    index: int,
    code: str,
    title: str,
    hoop_x: float,
    optimal_power: float,
    half_window: float,
    hoop_radius: int,
    flaming: bool,
    is_bonus: bool,
    base_points: int,
    intro_text: str,
    success_text: str,
) -> LevelSpec:
    """Sestaví definici kola se sladěnou pozicí obruče podle fyziky odrazu."""
    return LevelSpec(
        index=index,
        code=code,
        title=title,
        hoop_x=hoop_x,
        hoop_y=_compute_hoop_y(hoop_x, optimal_power),
        hoop_radius=hoop_radius,
        min_power=round(max(0.05, optimal_power - half_window), 4),
        max_power=round(min(0.98, optimal_power + half_window), 4),
        optimal_power=optimal_power,
        flaming=flaming,
        is_bonus=is_bonus,
        base_points=base_points,
        intro_text=intro_text,
        success_text=success_text,
    )


LEVELS: tuple[LevelSpec, ...] = (
    _make_level(
        index=1,
        code="Level 1",
        title="Zahřívací kopec",
        hoop_x=240.0,
        optimal_power=0.34,
        half_window=0.12,
        hoop_radius=24,
        flaming=False,
        is_bonus=False,
        base_points=100,
        intro_text="Podrž GO a rozjeď saně přes první obruč!",
        success_text="Skvělý start! Kočka si ani nenačechrala kožich.",
    ),
    _make_level(
        index=2,
        code="Level 2",
        title="Zasněžená vyhlídka",
        hoop_x=274.0,
        optimal_power=0.45,
        half_window=0.09,
        hoop_radius=22,
        flaming=False,
        is_bonus=False,
        base_points=150,
        intro_text="Obruč je o kus dál — přidej trochu síly!",
        success_text="Čistý průlet! Diváci nadšeně mávají.",
    ),
    _make_level(
        index=3,
        code="Level 3",
        title="Ohnivá obruč!",
        hoop_x=308.0,
        optimal_power=0.56,
        half_window=0.07,
        hoop_radius=21,
        flaming=True,
        is_bonus=False,
        base_points=250,
        intro_text="Pozor — od teď obruč hoří! Miř přesně do středu.",
        success_text="Žhavý skok bez jediného ožehnutého vousku!",
    ),
    _make_level(
        index=4,
        code="Level 4",
        title="Horská propast",
        hoop_x=342.0,
        optimal_power=0.66,
        half_window=0.055,
        hoop_radius=20,
        flaming=True,
        is_bonus=False,
        base_points=350,
        intro_text="Delší let a užší okno síly. Pusher se musí opřít!",
        success_text="Nádhera! Celá posádka drží v řadě jako přibitá.",
    ),
    _make_level(
        index=5,
        code="Level 5",
        title="Ledový expres",
        hoop_x=374.0,
        optimal_power=0.75,
        half_window=0.04,
        hoop_radius=19,
        flaming=True,
        is_bonus=False,
        base_points=500,
        intro_text="Téměř profi skok! Načasuj uvolnění přesně.",
        success_text="Bravurní! Tenhle skok se zapíše do kroniky.",
    ),
    _make_level(
        index=6,
        code="Level 6",
        title="Finále šampionů",
        hoop_x=406.0,
        optimal_power=0.84,
        half_window=0.028,
        hoop_radius=18,
        flaming=True,
        is_bonus=False,
        base_points=750,
        intro_text="Nekompromisní šesté kolo — rozhodují setiny sekundy!",
        success_text="Mistrovský kousek! Čeká tě vánoční bonusové kolo!",
    ),
    _make_level(
        index=7,
        code="BONUS",
        title="Vánoční zlatá obruč",
        hoop_x=424.0,
        optimal_power=0.90,
        half_window=0.028,
        hoop_radius=18,
        flaming=True,
        is_bonus=True,
        base_points=1200,
        intro_text="BONUSOVÉ KOLO! Plný rozběh do zlaté ohnivé obruče!",
        success_text="Perfektní vánoční finále! Šťastné svátky!",
    ),
)


def get_level(level_index: int) -> LevelSpec:
    """Vrátí definici kola podle 0-based indexu (oříznuto na platný rozsah).

    Args:
        level_index: Index kola v rozsahu ``0`` až ``len(LEVELS) - 1``.

    Returns:
        Odpovídající ``LevelSpec``.
    """
    clamped = max(0, min(level_index, len(LEVELS) - 1))
    return LEVELS[clamped]
