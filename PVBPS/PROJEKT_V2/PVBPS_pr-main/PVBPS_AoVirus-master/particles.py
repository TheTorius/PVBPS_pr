"""Jednoduchý částicový systém pro zimní atmosféru a zpětnou vazbu (480x270 pixel art)."""

from __future__ import annotations

from dataclasses import dataclass
import math
import random

import pygame

import config


def _lerp_color(
    c1: tuple[int, int, int],
    c2: tuple[int, int, int],
    t: float,
) -> tuple[int, int, int]:
    """Lineární interpolace mezi dvěma RGB barvami."""
    k = max(0.0, min(1.0, t))
    return (
        int(c1[0] + (c2[0] - c1[0]) * k),
        int(c1[1] + (c2[1] - c1[1]) * k),
        int(c1[2] + (c2[2] - c1[2]) * k),
    )


@dataclass(slots=True)
class SnowFlakeParticle:
    """Padající sněhová vločka ve dvou hloubkových vrstvách."""

    x: float
    y: float
    vx: float
    vy: float
    size: int
    layer: int  # 0 = zadní pomalá vrstva, 1 = přední větší rychlejší vrstva
    phase: float
    sway_amp: float


@dataclass(slots=True)
class FireParticle:
    """Částice ohně a jemného kouře pro hořící obruč."""

    x: float
    y: float
    vx: float
    vy: float
    life: float
    max_life: float
    radius: float
    is_smoke: bool
    front: bool  # False = zadní oblouk obruče, True = přední oblouk


@dataclass(slots=True)
class EffectParticle:
    """Obecná herní částice (jiskry od skluznic, oblak sněhu, konfety, hvězdičky)."""

    x: float
    y: float
    vx: float
    vy: float
    gravity: float
    drag: float
    life: float
    max_life: float
    size: float
    color: tuple[int, int, int]
    kind: str  # "spark", "cloud", "confetti", "star"
    phase: float = 0.0
    shadow_color: tuple[int, int, int] | None = None


class ParticleSystem:
    """Spravuje 2-vrstvý sníh, oheň obruče, jiskry skluznic, oblaky sněhu a konfety."""

    def __init__(self, seed: int = 2026) -> None:
        self._rng = random.Random(seed)
        self.snow: list[SnowFlakeParticle] = []
        self.fire: list[FireParticle] = []
        self.effects: list[EffectParticle] = []
        self._time: float = 0.0
        self._fire_accum: float = 0.0
        self._init_snow()

    def _init_snow(self) -> None:
        self.snow.clear()
        # Zadní vrstva: drobné, pomalejší, chladnější vločky
        for _ in range(44):
            self.snow.append(
                SnowFlakeParticle(
                    x=self._rng.uniform(0.0, config.PIXEL_WIDTH),
                    y=self._rng.uniform(0.0, config.PIXEL_HEIGHT),
                    vx=self._rng.uniform(-9.0, -3.0),
                    vy=self._rng.uniform(12.0, 22.0),
                    size=1,
                    layer=0,
                    phase=self._rng.uniform(0.0, math.tau),
                    sway_amp=self._rng.uniform(3.0, 7.0),
                )
            )
        # Přední vrstva: větší a rychlejší jasné vločky
        for _ in range(30):
            self.snow.append(
                SnowFlakeParticle(
                    x=self._rng.uniform(0.0, config.PIXEL_WIDTH),
                    y=self._rng.uniform(0.0, config.PIXEL_HEIGHT),
                    vx=self._rng.uniform(-22.0, -10.0),
                    vy=self._rng.uniform(32.0, 56.0),
                    size=2 if self._rng.random() < 0.8 else 3,
                    layer=1,
                    phase=self._rng.uniform(0.0, math.tau),
                    sway_amp=self._rng.uniform(6.0, 14.0),
                )
            )

    def clear_transient(self) -> None:
        """Vyčistí krátkodobé efekty (sníh nechá plynule padat dál)."""
        self.effects.clear()

    def clear_fire(self) -> None:
        """Odstraní částice ohně (např. při změně kola)."""
        self.fire.clear()
        self._fire_accum = 0.0

    # -----------------------------------------------------------------------
    # Emise částic
    # -----------------------------------------------------------------------
    def emit_hoop_fire(
        self,
        hx: float,
        hy: float,
        rx: float,
        ry: float,
        dt: float,
    ) -> None:
        """Generuje stoupající a zmenšující se plameny + jemný kouř podél obruče."""
        self._fire_accum += dt * 95.0
        count = int(self._fire_accum)
        self._fire_accum -= count
        if count <= 0:
            return

        for _ in range(min(count, 10)):
            ang = self._rng.uniform(0.0, math.tau)
            front = math.cos(ang) >= 0.0
            px = hx + math.cos(ang) * rx + self._rng.uniform(-1.2, 1.2)
            py = hy + math.sin(ang) * ry + self._rng.uniform(-1.2, 1.2)

            # Plamenná kulička (žlutý střed -> oranžová -> červená)
            life = self._rng.uniform(0.24, 0.52)
            self.fire.append(
                FireParticle(
                    x=px,
                    y=py,
                    vx=self._rng.uniform(-8.0, 6.0),
                    vy=self._rng.uniform(-34.0, -16.0),
                    life=life,
                    max_life=life,
                    radius=self._rng.uniform(2.2, 4.0),
                    is_smoke=False,
                    front=front,
                )
            )

            # Občas jemný stoupající kouř nad horními plameny
            if self._rng.random() < 0.20:
                smoke_life = self._rng.uniform(0.55, 0.95)
                self.fire.append(
                    FireParticle(
                        x=px + self._rng.uniform(-1.5, 1.5),
                        y=py - 3.0,
                        vx=self._rng.uniform(-12.0, -2.0),
                        vy=self._rng.uniform(-22.0, -12.0),
                        life=smoke_life,
                        max_life=smoke_life,
                        radius=self._rng.uniform(2.2, 3.6),
                        is_smoke=True,
                        front=front,
                    )
                )

        # Pojistka proti přetečení počtu částic
        if len(self.fire) > 220:
            self.fire = self.fire[-220:]

    def prewarm_hoop_fire(self, hx: float, hy: float, rx: float, ry: float) -> None:
        """Předehřeje oheň na obruči, aby hořela hned na prvním snímku kola."""
        self.clear_fire()
        for _ in range(18):
            self.emit_hoop_fire(hx, hy, rx, ry, 0.025)
            self._update_fire(0.025)

    def spawn_runner_sparks(
        self,
        x: float,
        y: float,
        angle_deg: float,
        intensity: float = 1.0,
    ) -> None:
        """Odletující jiskry sněhu a ledový sprej od skluznic při rozjezdu po rampě."""
        rad = math.radians(angle_deg)
        # Skluznice odhazují sníh dozadu a šikmo nahoru proti směru jízdy
        back_x = -math.cos(rad)
        back_y = -math.sin(rad)
        count = 3 if intensity > 0.6 else 2
        for _ in range(count):
            speed = self._rng.uniform(34.0, 82.0) * (0.75 + 0.5 * intensity)
            vx = back_x * speed + self._rng.uniform(-18.0, 6.0)
            vy = back_y * speed - self._rng.uniform(22.0, 58.0)
            life = self._rng.uniform(0.22, 0.48)
            color = (
                config.COLOR_SNOW_BRIGHT
                if self._rng.random() < 0.72
                else config.COLOR_SKY_MID
            )
            self.effects.append(
                EffectParticle(
                    x=x + self._rng.uniform(-4.0, 2.0),
                    y=y + self._rng.uniform(-1.5, 2.0),
                    vx=vx,
                    vy=vy,
                    gravity=145.0,
                    drag=1.2,
                    life=life,
                    max_life=life,
                    size=self._rng.choice((1.5, 2.0, 2.5)),
                    color=color,
                    kind="spark",
                )
            )

    def spawn_pusher_kick_dust(self, x: float, y: float) -> None:
        """Drobné sněhové jiskry od kmitajících bot pushera při silném nabíjení."""
        life = self._rng.uniform(0.18, 0.34)
        self.effects.append(
            EffectParticle(
                x=x + self._rng.uniform(-3.0, 3.0),
                y=y + self._rng.uniform(-1.0, 1.0),
                vx=self._rng.uniform(-36.0, -10.0),
                vy=self._rng.uniform(-28.0, -10.0),
                gravity=110.0,
                drag=2.0,
                life=life,
                max_life=life,
                size=self._rng.choice((1.0, 2.0)),
                color=config.COLOR_SNOW_BRIGHT,
                kind="spark",
            )
        )

    def spawn_crash_snow_cloud(self, x: float, y: float) -> None:
        """Výrazný oblak sněhu a odletující hroudy v místě dopadu při CRASH."""
        # Nadýchané stoupající oblaky sněhu (kruhové chumáče s modro-fialovým stínem)
        for _ in range(22):
            ang = self._rng.uniform(-math.pi * 0.95, -math.pi * 0.05)
            spd = self._rng.uniform(14.0, 62.0)
            life = self._rng.uniform(0.45, 0.95)
            self.effects.append(
                EffectParticle(
                    x=x + self._rng.uniform(-10.0, 10.0),
                    y=y + self._rng.uniform(-4.0, 2.0),
                    vx=math.cos(ang) * spd,
                    vy=math.sin(ang) * spd - self._rng.uniform(8.0, 24.0),
                    gravity=42.0,
                    drag=2.4,
                    life=life,
                    max_life=life,
                    size=self._rng.uniform(3.5, 7.5),
                    color=config.COLOR_SNOW_BRIGHT
                    if self._rng.random() < 0.7
                    else config.COLOR_SNOW_MID,
                    shadow_color=config.COLOR_SNOW_SHADOW,
                    kind="cloud",
                )
            )

        # Rychlé rozletující se sněhové jiskry
        for _ in range(26):
            life = self._rng.uniform(0.32, 0.78)
            self.effects.append(
                EffectParticle(
                    x=x + self._rng.uniform(-8.0, 8.0),
                    y=y + self._rng.uniform(-3.0, 2.0),
                    vx=self._rng.uniform(-95.0, 95.0),
                    vy=self._rng.uniform(-115.0, -30.0),
                    gravity=210.0,
                    drag=0.7,
                    life=life,
                    max_life=life,
                    size=self._rng.choice((1.0, 2.0, 2.0)),
                    color=config.COLOR_SNOW_BRIGHT
                    if self._rng.random() < 0.65
                    else config.COLOR_SNOW_MID,
                    kind="spark",
                )
            )

    def spawn_hoop_celebration(self, x: float, y: float, *, is_bonus: bool = False) -> None:
        """Oslavné konfety a zimní třpytivé jiskry při průletu obručí."""
        confetti_palette = (
            config.COLOR_FESTIVE_RED,
            config.COLOR_FESTIVE_GREEN,
            config.COLOR_FESTIVE_GOLD,
            config.COLOR_FESTIVE_BLUE,
            config.COLOR_SNOW_BRIGHT,
        )
        star_palette = (
            config.COLOR_FESTIVE_GOLD,
            config.COLOR_SNOW_BRIGHT,
            config.COLOR_SKY_MID,
        )

        # Konfety
        n_confetti = 36 if is_bonus else 26
        for _ in range(n_confetti):
            life = self._rng.uniform(0.75, 1.45)
            self.effects.append(
                EffectParticle(
                    x=x + self._rng.uniform(-8.0, 8.0),
                    y=y + self._rng.uniform(-14.0, 14.0),
                    vx=self._rng.uniform(-88.0, 105.0),
                    vy=self._rng.uniform(-118.0, -18.0),
                    gravity=98.0,
                    drag=1.5,
                    life=life,
                    max_life=life,
                    size=self._rng.choice((2.0, 3.0)),
                    color=self._rng.choice(confetti_palette),
                    kind="confetti",
                    phase=self._rng.uniform(0.0, math.tau),
                )
            )

        # Zimní jiskry / 4-cípé hvězdičky
        n_stars = 20 if is_bonus else 14
        for _ in range(n_stars):
            life = self._rng.uniform(0.45, 0.95)
            self.effects.append(
                EffectParticle(
                    x=x + self._rng.uniform(-10.0, 10.0),
                    y=y + self._rng.uniform(-16.0, 16.0),
                    vx=self._rng.uniform(-70.0, 85.0),
                    vy=self._rng.uniform(-90.0, 20.0),
                    gravity=38.0,
                    drag=1.8,
                    life=life,
                    max_life=life,
                    size=self._rng.choice((2.0, 3.0)),
                    color=self._rng.choice(star_palette),
                    kind="star",
                    phase=self._rng.uniform(0.0, math.tau),
                )
            )

    def spawn_win_sparkle(self) -> None:
        """Průběžné oslavné konfety a hvězdičky na vítězné obrazovce."""
        if self._rng.random() > 0.35:
            return
        x = self._rng.uniform(30.0, config.PIXEL_WIDTH - 30.0)
        y = self._rng.uniform(18.0, 90.0)
        palette = (
            config.COLOR_FESTIVE_RED,
            config.COLOR_FESTIVE_GREEN,
            config.COLOR_FESTIVE_GOLD,
            config.COLOR_SNOW_BRIGHT,
        )
        life = self._rng.uniform(0.9, 1.6)
        kind = "star" if self._rng.random() < 0.35 else "confetti"
        self.effects.append(
            EffectParticle(
                x=x,
                y=y,
                vx=self._rng.uniform(-32.0, 32.0),
                vy=self._rng.uniform(-35.0, 10.0),
                gravity=55.0,
                drag=1.2,
                life=life,
                max_life=life,
                size=self._rng.choice((2.0, 3.0)),
                color=self._rng.choice(palette),
                kind=kind,
                phase=self._rng.uniform(0.0, math.tau),
            )
        )

    # -----------------------------------------------------------------------
    # Aktualizace
    # -----------------------------------------------------------------------
    def update(self, dt: float) -> None:
        """Posune simulaci všech částic o krok ``dt``."""
        step = max(0.0, min(dt, 0.05))
        if step <= 0.0:
            return
        self._time += step
        self._update_snow(step)
        self._update_fire(step)
        self._update_effects(step)

    def _update_snow(self, dt: float) -> None:
        for flake in self.snow:
            sway = math.sin(self._time * (1.4 + flake.layer * 0.9) + flake.phase) * flake.sway_amp
            flake.x += (flake.vx + sway) * dt
            flake.y += flake.vy * dt
            if flake.y > config.PIXEL_HEIGHT + 2:
                flake.y = -3.0
                flake.x = self._rng.uniform(0.0, config.PIXEL_WIDTH + 24.0)
            if flake.x < -4.0:
                flake.x = config.PIXEL_WIDTH + 3.0
            elif flake.x > config.PIXEL_WIDTH + 28.0:
                flake.x = -2.0

    def _update_fire(self, dt: float) -> None:
        alive: list[FireParticle] = []
        for p in self.fire:
            p.life -= dt
            if p.life <= 0.0:
                continue
            p.x += p.vx * dt
            p.y += p.vy * dt
            if p.is_smoke:
                p.vx += (-4.0 - p.vx) * dt * 0.8
                p.vy *= max(0.0, 1.0 - dt * 0.6)
            else:
                # Plameny mírně zrychlují vzhůru a chvějí se
                p.vy -= 14.0 * dt
                p.x += math.sin(self._time * 22.0 + p.y * 0.3) * 8.0 * dt
            alive.append(p)
        self.fire = alive

    def _update_effects(self, dt: float) -> None:
        alive: list[EffectParticle] = []
        for p in self.effects:
            p.life -= dt
            if p.life <= 0.0:
                continue
            damp = max(0.0, 1.0 - p.drag * dt)
            p.vx *= damp
            p.vy = p.vy * damp + p.gravity * dt
            if p.kind == "confetti":
                p.vx += math.sin(self._time * 8.0 + p.phase) * 28.0 * dt
            p.x += p.vx * dt
            p.y += p.vy * dt
            alive.append(p)
        if len(alive) > 320:
            alive = alive[-320:]
        self.effects = alive

    # -----------------------------------------------------------------------
    # Vykreslování (přímo na 480x270 pixelové plátno)
    # -----------------------------------------------------------------------
    def draw_snow_back(self, surf: pygame.Surface) -> None:
        """Zadní vrstva padajícího sněhu (pomalé drobné vločky)."""
        color = config.COLOR_SNOW_BACK_FLAKE
        for flake in self.snow:
            if flake.layer == 0:
                surf.fill(color, (int(flake.x), int(flake.y), 1, 1))

    def draw_snow_front(self, surf: pygame.Surface) -> None:
        """Přední vrstva padajícího sněhu (větší a rychlejší vločky)."""
        bright = config.COLOR_SNOW_BRIGHT
        tint = config.COLOR_SNOW_MID
        for flake in self.snow:
            if flake.layer != 1:
                continue
            ix, iy = int(flake.x), int(flake.y)
            if flake.size <= 2:
                surf.fill(bright, (ix, iy, 2, 2))
            else:
                # Malý pixelový křížek pro největší vločky v popředí
                surf.fill(tint, (ix, iy, 3, 3))
                surf.fill(bright, (ix + 1, iy, 1, 3))
                surf.fill(bright, (ix, iy + 1, 3, 1))

    def draw_hoop_fire(self, surf: pygame.Surface, *, front: bool) -> None:
        """Vykreslí dynamický oheň obruče (kouř vzadu, červené->oranžové->žluté jádro)."""
        # Nejdříve jemný kouř
        for p in self.fire:
            if p.front != front or not p.is_smoke:
                continue
            ratio = p.life / p.max_life  # 1 -> 0
            r = max(1, int(p.radius * (0.45 + 0.55 * ratio)))
            col = _lerp_color(config.COLOR_SNOW_MID, config.COLOR_SMOKE, ratio)
            pygame.draw.circle(surf, col, (int(p.x), int(p.y)), r)

        # Poté plamenné kruhy: stoupají, zmenšují se a přecházejí ze žluté do červené
        for p in self.fire:
            if p.front != front or p.is_smoke:
                continue
            age = 1.0 - (p.life / p.max_life)  # 0 (nový) -> 1 (starý)
            r = max(1, int(round(p.radius * (1.0 - age * 0.72))))
            if age < 0.30:
                col = _lerp_color(config.COLOR_FLAME_INNER, config.COLOR_FLAME_OUTER, age / 0.30)
            else:
                col = _lerp_color(
                    config.COLOR_FLAME_OUTER,
                    config.COLOR_FLAME_RED,
                    (age - 0.30) / 0.70,
                )
            ix, iy = int(p.x), int(p.y)
            pygame.draw.circle(surf, col, (ix, iy), r)
            # Jasné žluté jádro u čerstvých plamenů
            if age < 0.25 and r >= 2:
                pygame.draw.circle(surf, config.COLOR_FLAME_INNER, (ix, iy), max(1, r - 1))

    def draw_effects(self, surf: pygame.Surface) -> None:
        """Vykreslí oblaky sněhu, jiskry skluznic, konfety a zimní hvězdičky."""
        for p in self.effects:
            ratio = p.life / p.max_life
            ix, iy = int(p.x), int(p.y)

            if p.kind == "cloud":
                # Oblak sněhu: nejprve se nafoukne, pak se zmenšuje; má modro-fialový spodní stín
                grow = 1.0 + (1.0 - ratio) * 0.35 if ratio > 0.65 else ratio / 0.65
                r = max(1, int(round(p.size * grow)))
                if p.shadow_color is not None and r >= 2:
                    pygame.draw.circle(surf, p.shadow_color, (ix, iy + 1), r)
                pygame.draw.circle(surf, p.color, (ix, iy), max(1, r - (1 if r >= 4 else 0)))

            elif p.kind == "spark":
                sz = max(1, int(round(p.size * (0.45 + 0.55 * ratio))))
                surf.fill(config.COLOR_SNOW_SHADOW_DEEP, (ix, iy + 1, sz, sz))
                surf.fill(p.color, (ix, iy, sz, sz))

            elif p.kind == "confetti":
                # Rotující/překlápějící se obdélníček konfety
                flip = abs(math.sin(self._time * 14.0 + p.phase))
                w = max(1, int(round(p.size)))
                h = max(1, int(round(p.size * (0.4 + 0.6 * flip))))
                surf.fill(config.COLOR_INK, (ix - 1, iy - 1, w + 2, h + 2))
                surf.fill(p.color, (ix, iy, w, h))

            elif p.kind == "star":
                # Třpytivá 4-cípá zimní jiskra
                twinkle = 0.5 + 0.5 * math.sin(self._time * 18.0 + p.phase)
                arm = max(1, int(round(p.size * ratio * (0.6 + 0.6 * twinkle))))
                pygame.draw.line(surf, p.color, (ix - arm, iy), (ix + arm, iy), 1)
                pygame.draw.line(surf, p.color, (ix, iy - arm), (ix, iy + arm), 1)
                surf.fill(config.COLOR_SNOW_BRIGHT, (ix, iy, 1, 1))
