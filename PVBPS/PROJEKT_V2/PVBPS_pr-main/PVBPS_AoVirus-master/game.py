"""Herní logika, fyzika letu, vyhodnocení okna síly a skóre pro Toboggan Jump."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math
import random

import config
from levels import LEVELS, LevelSpec, get_level


class GameState(Enum):
    """Hlavní stavy stavového automatu aplikace."""

    TITLE = "TITLE"
    ABOUT = "ABOUT"
    PLAY = "PLAY"
    SUCCESS = "SUCCESS"
    CRASH = "CRASH"
    WIN = "WIN"


class JumpPhase(Enum):
    """Fáze jednotlivého pokusu uvnitř stavu ``PLAY``."""

    READY = "READY"
    CHARGING = "CHARGING"
    SLIDING = "SLIDING"
    FLYING = "FLYING"
    CELEBRATING = "CELEBRATING"
    CRASHING = "CRASHING"


class JumpOutcome(Enum):
    """Výsledek vyhodnocení síly odrazu."""

    PENDING = "PENDING"
    SHORT = "SHORT"
    SUCCESS = "SUCCESS"
    OVERSHOOT = "OVERSHOOT"


@dataclass(slots=True)
class SnowFlake:
    """Jedna padající vločka ve scéně."""

    x: float
    y: float
    vy: float
    vx: float
    size: int


@dataclass(slots=True)
class Particle:
    """Krátkodobá částice (sníh při pádu, jiskry z obruče, oslavné konfety)."""

    x: float
    y: float
    vx: float
    vy: float
    life: float
    max_life: float
    color: tuple[int, int, int]
    size: int = 2


@dataclass(slots=True)
class TumblePiece:
    """Rozkutálený člen posádky / kočka při pádu ze svahu."""

    x: float
    y: float
    vx: float
    vy: float
    angle: float
    spin: float
    kind: str  # "crew0".."crew3" nebo "cat"


@dataclass(slots=True)
class SledState:
    """Aktuální poloha, rychlost a náklon saní v logickém rozlišení."""

    x: float = config.RAMP_START_X
    y: float = config.RAMP_START_Y
    vx: float = 0.0
    vy: float = 0.0
    angle_deg: float = 28.0
    passed_hoop: bool = False


@dataclass(slots=True)
class JumpSummary:
    """Informace o právě skončeném pokusu pro obrazovky SUCCESS / CRASH."""

    outcome: JumpOutcome = JumpOutcome.PENDING
    power_used: float = 0.0
    points_earned: int = 0
    precision_bonus: int = 0
    feedback: str = ""


def ramp_point(progress: float) -> tuple[float, float, float]:
    """Vypočítá pozici a sklon saní na křivce skokanského můstku.

    Args:
        progress: Normalizovaný postup po rampě ``0.0`` (start) až ``1.0`` (hrana).

    Returns:
        Trojice ``(x, y, angle_deg)``, kde kladný úhel znamená náklon přídě dolů
        a záporný náklon přídě nahoru směrem k odrazu.
    """
    t = max(0.0, min(1.0, progress))
    # Kvadratická Bézierova křivka: start -> prohlubeň -> zvednutá odrazová hrana
    x0, y0 = config.RAMP_START_X, config.RAMP_START_Y
    x1, y1 = 104.0, 206.0
    x2, y2 = config.RAMP_LIP_X, config.RAMP_LIP_Y

    inv = 1.0 - t
    x = inv * inv * x0 + 2.0 * inv * t * x1 + t * t * x2
    y = inv * inv * y0 + 2.0 * inv * t * y1 + t * t * y2

    dx = 2.0 * inv * (x1 - x0) + 2.0 * t * (x2 - x1)
    dy = 2.0 * inv * (y1 - y0) + 2.0 * t * (y2 - y1)
    angle_deg = math.degrees(math.atan2(dy, dx))
    return x, y, angle_deg


def evaluate_power(power: float, level: LevelSpec) -> JumpOutcome:
    """Vyhodnotí, zda síla odrazu spadá do cílového okna daného kola.

    Args:
        power: Normalizovaná síla v intervalu ``[0.0, 1.0]``.
        level: Definice aktuálního kola.

    Returns:
        ``JumpOutcome.SHORT``, ``JumpOutcome.SUCCESS`` nebo ``JumpOutcome.OVERSHOOT``.
    """
    if power < level.min_power:
        return JumpOutcome.SHORT
    if power > level.max_power:
        return JumpOutcome.OVERSHOOT
    return JumpOutcome.SUCCESS


def compute_launch_velocity(power: float) -> tuple[float, float]:
    """Převede sílu z power baru na počáteční vektor rychlosti ``(vx, vy)``.

    Args:
        power: Normalizovaná síla v intervalu ``[0.0, 1.0]``.

    Returns:
        Dvojice ``(vx, vy)`` v pixelech za sekundu.
    """
    clamped = max(0.0, min(1.0, power))
    speed = config.MIN_LAUNCH_SPEED + clamped * (
        config.MAX_LAUNCH_SPEED - config.MIN_LAUNCH_SPEED
    )
    angle_rad = math.radians(config.LAUNCH_ANGLE_DEG)
    return speed * math.cos(angle_rad), -speed * math.sin(angle_rad)


def calculate_points(power: float, level: LevelSpec, tries: int) -> tuple[int, int]:
    """Spočítá základní body a bonus za přesnost zásahu středu obruče.

    Args:
        power: Použitá síla odrazu.
        level: Definice splněného kola.
        tries: Počet pokusů v tomto kole (1 = první pokus).

    Returns:
        Dvojice ``(celkové_body, precision_bonus)``.
    """
    half_win = max(0.001, level.window_width / 2.0)
    accuracy = max(0.0, 1.0 - abs(power - level.optimal_power) / half_win)
    precision_bonus = int(round(accuracy * (100 if not level.is_bonus else 250)))
    first_try_bonus = 50 if tries == 1 else 0
    total = level.base_points + precision_bonus + first_try_bonus
    return total, precision_bonus


@dataclass
class TobogganGame:
    """Stav hry a fyzikální simulace Toboggan Jump bez závislosti na pygame."""

    state: GameState = GameState.TITLE
    level_index: int = 0
    tries_in_level: int = 1
    total_tries: int = 0
    score: int = 0

    phase: JumpPhase = JumpPhase.READY
    power: float = 0.0
    power_dir: int = 1
    last_try_power: float | None = None
    last_try_outcome: JumpOutcome = JumpOutcome.PENDING

    slide_timer: float = 0.0
    phase_timer: float = 0.0
    elapsed_time: float = 0.0
    pusher_strain: float = 0.0
    spectators_cheering: bool = False

    sled: SledState = field(default_factory=SledState)
    current_outcome: JumpOutcome = JumpOutcome.PENDING
    last_summary: JumpSummary = field(default_factory=JumpSummary)

    snowflakes: list[SnowFlake] = field(default_factory=list)
    particles: list[Particle] = field(default_factory=list)
    tumble_pieces: list[TumblePiece] = field(default_factory=list)
    pending_sounds: list[str] = field(default_factory=list)

    _rng: random.Random = field(default_factory=lambda: random.Random(2002))

    def __post_init__(self) -> None:
        self._init_snow()
        self.reset_attempt(keep_last_marker=False)

    @property
    def current_level(self) -> LevelSpec:
        """Aktuální definice kola."""
        return get_level(self.level_index)

    @property
    def total_levels(self) -> int:
        """Celkový počet kol včetně bonusového kola."""
        return len(LEVELS)

    def _init_snow(self) -> None:
        self.snowflakes.clear()
        for _ in range(58):
            self.snowflakes.append(
                SnowFlake(
                    x=self._rng.uniform(0.0, config.PIXEL_WIDTH),
                    y=self._rng.uniform(0.0, config.PIXEL_HEIGHT),
                    vy=self._rng.uniform(16.0, 42.0),
                    vx=self._rng.uniform(-12.0, -3.0),
                    size=1 if self._rng.random() < 0.7 else 2,
                )
            )

    def start_new_game(self) -> None:
        """Zahájí novou hru od 1. kola a vynuluje skóre i počítadla."""
        self.level_index = 0
        self.tries_in_level = 1
        self.total_tries = 0
        self.score = 0
        self.state = GameState.PLAY
        self.reset_attempt(keep_last_marker=False)

    def open_about(self) -> None:
        """Přepne na informační obrazovku O hře."""
        self.state = GameState.ABOUT

    def return_to_title(self) -> None:
        """Vrátí aplikaci na titulní obrazovku."""
        self.state = GameState.TITLE
        self.spectators_cheering = False

    def reset_attempt(self, *, keep_last_marker: bool = True) -> None:
        """Připraví saně zpět na vrchol rampy pro nový pokus aktuálního kola."""
        x, y, angle = ramp_point(0.0)
        self.sled = SledState(x=x, y=y, vx=0.0, vy=0.0, angle_deg=angle, passed_hoop=False)
        self.phase = JumpPhase.READY
        self.power = 0.0
        self.power_dir = 1
        self.slide_timer = 0.0
        self.phase_timer = 0.0
        self.pusher_strain = 0.0
        self.spectators_cheering = False
        self.current_outcome = JumpOutcome.PENDING
        self.tumble_pieces.clear()
        self.particles.clear()
        if not keep_last_marker:
            self.last_try_power = None
            self.last_try_outcome = JumpOutcome.PENDING

    def retry_level(self) -> None:
        """Po pádu vrátí hráče na stejné kolo a zvýší počítadlo pokusů."""
        self.tries_in_level += 1
        self.state = GameState.PLAY
        self.reset_attempt(keep_last_marker=True)

    def advance_level(self) -> None:
        """Posune hru na další kolo, případně na vítěznou obrazovku po bonusu."""
        if self.level_index + 1 >= self.total_levels:
            self.state = GameState.WIN
            self.spectators_cheering = True
            self.pending_sounds.append("win")
            return

        self.level_index += 1
        self.tries_in_level = 1
        self.state = GameState.PLAY
        self.reset_attempt(keep_last_marker=False)

    def begin_charge(self) -> None:
        """Spustí plnění power baru při stisknutí GO (mezerník / myš)."""
        if self.state != GameState.PLAY or self.phase != JumpPhase.READY:
            return
        self.phase = JumpPhase.CHARGING
        self.power = 0.02
        self.power_dir = 1
        self.pusher_strain = 0.1

    def release_charge(self) -> None:
        """Uvolní GO a spustí sjezd saní z rampy podle nabité síly."""
        if self.state != GameState.PLAY or self.phase != JumpPhase.CHARGING:
            return
        self.total_tries += 1
        self.last_try_power = self.power
        self.current_outcome = evaluate_power(self.power, self.current_level)
        self.last_try_outcome = self.current_outcome
        self.phase = JumpPhase.SLIDING
        self.slide_timer = 0.0
        self.pusher_strain = 1.0
        self.pending_sounds.append("launch")

    def pop_sounds(self) -> list[str]:
        """Vrátí a vyprázdní frontu zvukových událostí pro audio vrstvu."""
        if not self.pending_sounds:
            return []
        sounds = list(self.pending_sounds)
        self.pending_sounds.clear()
        return sounds

    def update(self, dt: float) -> None:
        """Posune simulaci sněhu, částic a fyziky letu o časový krok ``dt``."""
        step = min(max(dt, 0.0), 0.05)
        self.elapsed_time += step
        self._update_snow(step)
        self._update_particles(step)

        if self.state != GameState.PLAY:
            if self.state == GameState.WIN and self._rng.random() < 0.25:
                self._spawn_confetti(
                    self._rng.uniform(40.0, config.PIXEL_WIDTH - 40.0),
                    self._rng.uniform(35.0, 120.0),
                    count=4,
                )
            return

        if self.phase == JumpPhase.CHARGING:
            self._update_charging(step)
        elif self.phase == JumpPhase.SLIDING:
            self._update_sliding(step)
        elif self.phase == JumpPhase.FLYING:
            self._update_flying(step)
        elif self.phase == JumpPhase.CELEBRATING:
            self._update_celebrating(step)
        elif self.phase == JumpPhase.CRASHING:
            self._update_crashing(step)

    def _update_snow(self, dt: float) -> None:
        for flake in self.snowflakes:
            flake.x += flake.vx * dt
            flake.y += flake.vy * dt
            if flake.y > config.PIXEL_HEIGHT:
                flake.y = -2.0
                flake.x = self._rng.uniform(0.0, config.PIXEL_WIDTH + 20.0)
            if flake.x < -4.0:
                flake.x = config.PIXEL_WIDTH + 2.0

    def _update_particles(self, dt: float) -> None:
        alive: list[Particle] = []
        for p in self.particles:
            p.life -= dt
            if p.life <= 0.0:
                continue
            p.x += p.vx * dt
            p.y += p.vy * dt
            p.vy += 120.0 * dt
            alive.append(p)
        self.particles = alive

    def _update_charging(self, dt: float) -> None:
        prev_step = int(self.power * 16)
        self.power += self.power_dir * config.POWER_CHARGE_SPEED * dt
        if self.power >= 1.0:
            self.power = 1.0
            self.power_dir = -1
        elif self.power <= 0.04:
            self.power = 0.04
            self.power_dir = 1

        self.pusher_strain = min(1.0, 0.25 + self.power * 0.75)
        new_step = int(self.power * 16)
        if new_step != prev_step:
            self.pending_sounds.append("tick")

    def _update_sliding(self, dt: float) -> None:
        # Kvadratické zrychlení po rampě (silnější nabití = svižnější rozjezd)
        speed_factor = 0.85 + self.power * 0.45
        self.slide_timer += dt * speed_factor
        progress = min(1.0, self.slide_timer / config.RAMP_SLIDE_DURATION)
        eased = progress * progress

        x, y, angle = ramp_point(eased)
        self.sled.x = x
        self.sled.y = y
        self.sled.angle_deg = angle
        self.pusher_strain = max(0.0, self.pusher_strain - dt * 2.5)

        if self._rng.random() < 0.6:
            self._spawn_snow_puff(x - 10.0, y + 4.0, count=1)

        if progress >= 1.0:
            vx, vy = compute_launch_velocity(self.power)
            self.sled.x = config.RAMP_LIP_X
            self.sled.y = config.RAMP_LIP_Y
            self.sled.vx = vx
            self.sled.vy = vy
            self.phase = JumpPhase.FLYING

    def _update_flying(self, dt: float) -> None:
        level = self.current_level
        prev_x = self.sled.x

        self.sled.x += self.sled.vx * dt
        self.sled.y += self.sled.vy * dt
        self.sled.vy += config.GRAVITY * dt
        self.sled.angle_deg = max(
            -42.0,
            min(55.0, math.degrees(math.atan2(self.sled.vy, max(1.0, self.sled.vx)))),
        )

        # Průlet rovinou obruče
        if not self.sled.passed_hoop and prev_x < level.hoop_x <= self.sled.x:
            if self.current_outcome == JumpOutcome.SUCCESS:
                self.sled.passed_hoop = True
                self.spectators_cheering = True
                self._spawn_confetti(level.hoop_x, level.hoop_y, count=26)
                self.pending_sounds.append("fanfare")
                self.phase = JumpPhase.CELEBRATING
                self.phase_timer = 0.0
                return

        # Dopad na zem nebo opuštění obrazovky
        hit_ground = self.sled.y >= config.GROUND_Y - 6.0
        left_screen = self.sled.x > config.PIXEL_WIDTH + 24.0
        if hit_ground or left_screen:
            if self.current_outcome == JumpOutcome.SUCCESS:
                self._finish_success()
            else:
                self._trigger_crash()

    def _update_celebrating(self, dt: float) -> None:
        # Saně plynule dokloužou za obruč a poté se zobrazí "You Made It!"
        self.phase_timer += dt
        self.sled.x += self.sled.vx * dt
        if self.sled.y < config.GROUND_Y - 6.0:
            self.sled.y += self.sled.vy * dt
            self.sled.vy += config.GRAVITY * dt
            self.sled.angle_deg = max(
                -35.0,
                min(30.0, math.degrees(math.atan2(self.sled.vy, max(1.0, self.sled.vx)))),
            )
        else:
            self.sled.y = config.GROUND_Y - 6.0
            self.sled.vx *= max(0.0, 1.0 - dt * 2.2)
            self.sled.angle_deg = 0.0
            if self._rng.random() < 0.45:
                self._spawn_snow_puff(self.sled.x - 10.0, self.sled.y + 4.0, count=1)

        if self.phase_timer >= 0.85:
            self._finish_success()

    def _update_crashing(self, dt: float) -> None:
        self.phase_timer += dt
        for piece in self.tumble_pieces:
            piece.x += piece.vx * dt
            piece.y += piece.vy * dt
            piece.vy += config.GRAVITY * 0.9 * dt
            piece.angle += piece.spin * dt
            if piece.y >= config.GROUND_Y - 4.0:
                piece.y = config.GROUND_Y - 4.0
                piece.vy *= -0.32
                piece.vx *= 0.65
                piece.spin *= 0.6

        if self.phase_timer >= 0.95:
            self.state = GameState.CRASH

    def _finish_success(self) -> None:
        level = self.current_level
        points, precision = calculate_points(self.power, level, self.tries_in_level)
        self.score += points
        self.last_summary = JumpSummary(
            outcome=JumpOutcome.SUCCESS,
            power_used=self.power,
            points_earned=points,
            precision_bonus=precision,
            feedback=level.success_text,
        )
        self.state = GameState.SUCCESS

    def _trigger_crash(self) -> None:
        crash_x = min(self.sled.x, config.PIXEL_WIDTH - 22.0)
        crash_y = min(self.sled.y, config.GROUND_Y - 6.0)
        self.sled.x = crash_x
        self.sled.y = crash_y

        self._spawn_snow_puff(crash_x, crash_y, count=22)
        self.pending_sounds.append("crash")

        # Rozházej posádku a kočku do sněhu
        self.tumble_pieces.clear()
        for idx, kind in enumerate(("crew0", "crew1", "crew2", "crew3", "cat")):
            self.tumble_pieces.append(
                TumblePiece(
                    x=crash_x - 12.0 + idx * 6.0,
                    y=crash_y - 4.0,
                    vx=self._rng.uniform(-55.0, 65.0),
                    vy=self._rng.uniform(-115.0, -55.0),
                    angle=self._rng.uniform(-20.0, 20.0),
                    spin=self._rng.uniform(-340.0, 340.0),
                    kind=kind,
                )
            )

        if self.current_outcome == JumpOutcome.SHORT:
            feedback = "Málo síly! Saně spadly ze svahu před obručí."
        else:
            feedback = "Moc síly! Saně přeletěly vysoko nad obručí."

        self.last_summary = JumpSummary(
            outcome=self.current_outcome,
            power_used=self.power,
            points_earned=0,
            precision_bonus=0,
            feedback=feedback,
        )
        self.phase = JumpPhase.CRASHING
        self.phase_timer = 0.0

    def _spawn_snow_puff(self, x: float, y: float, count: int) -> None:
        for _ in range(count):
            life = self._rng.uniform(0.3, 0.75)
            self.particles.append(
                Particle(
                    x=x + self._rng.uniform(-6.0, 6.0),
                    y=y + self._rng.uniform(-3.0, 3.0),
                    vx=self._rng.uniform(-55.0, 55.0),
                    vy=self._rng.uniform(-90.0, -25.0),
                    life=life,
                    max_life=life,
                    color=config.COLOR_SNOW_BRIGHT
                    if self._rng.random() < 0.7
                    else config.COLOR_SNOW_MID,
                    size=self._rng.choice((2, 3)),
                )
            )

    def _spawn_confetti(self, x: float, y: float, count: int) -> None:
        palette = (
            config.COLOR_FESTIVE_RED,
            config.COLOR_FESTIVE_GREEN,
            config.COLOR_FESTIVE_GOLD,
            config.COLOR_SNOW_BRIGHT,
        )
        for _ in range(count):
            life = self._rng.uniform(0.55, 1.15)
            self.particles.append(
                Particle(
                    x=x + self._rng.uniform(-6.0, 6.0),
                    y=y + self._rng.uniform(-10.0, 10.0),
                    vx=self._rng.uniform(-90.0, 90.0),
                    vy=self._rng.uniform(-125.0, -30.0),
                    life=life,
                    max_life=life,
                    color=self._rng.choice(palette),
                    size=2,
                )
            )
