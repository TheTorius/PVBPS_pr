"""Procedurální chunky pixel-art grafika (480x270 škálovaná na okno) a syntetizované zvuky."""

from __future__ import annotations

from array import array
import logging
import math
import random

import pygame

import config
from game import GameState, JumpOutcome, JumpPhase, TobogganGame, ramp_point
from levels import LevelSpec
from particles import ParticleSystem

logger = logging.getLogger("toboggan.render")


# ---------------------------------------------------------------------------
# Pomocné barevné a pixel-art funkce
# ---------------------------------------------------------------------------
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


def _shade_color(color: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
    """Ztmaví nebo zesvětlí RGB barvu násobkem ``factor``."""
    return (
        max(0, min(255, int(color[0] * factor))),
        max(0, min(255, int(color[1] * factor))),
        max(0, min(255, int(color[2] * factor))),
    )


def _add_pixel_outline(
    surf: pygame.Surface,
    outline_color: tuple[int, int, int] = config.COLOR_INK,
) -> pygame.Surface:
    """Obalí neprůhledné pixely spritu ostrým 1px tmavým obrysem (4-sousednost)."""
    mask = pygame.mask.from_surface(surf, 128)
    silhouette = mask.to_surface(setcolor=outline_color, unsetcolor=(0, 0, 0, 0))
    out = pygame.Surface((surf.get_width() + 2, surf.get_height() + 2), pygame.SRCALPHA)
    out.blit(silhouette, (0, 1))
    out.blit(silhouette, (2, 1))
    out.blit(silhouette, (1, 0))
    out.blit(silhouette, (1, 2))
    out.blit(surf, (1, 1))
    return out


# ---------------------------------------------------------------------------
# Procedurální syntéza zvuků z PCM bufferu (bez externích .wav souborů)
# ---------------------------------------------------------------------------
def _synthesize_pcm(
    samples: list[float],
    volume: float = 0.45,
) -> bytes:
    """Převede seznam normalizovaných vzorků ``[-1, 1]`` na 16-bit mono PCM."""
    pcm = array("h")
    scale = int(32767 * max(0.0, min(1.0, volume)))
    for s in samples:
        clamped = max(-1.0, min(1.0, s))
        pcm.append(int(clamped * scale))
    return pcm.tobytes()


def _tone_wave(
    freq_start: float,
    freq_end: float,
    duration: float,
    sample_rate: int = config.AUDIO_SAMPLE_RATE,
    wave: str = "square",
) -> list[float]:
    """Vygeneruje krátký retro syntezátorový tón s obálkou fade-out."""
    count = max(1, int(sample_rate * duration))
    phase = 0.0
    out: list[float] = []
    for i in range(count):
        t = i / count
        freq = freq_start + (freq_end - freq_start) * t
        phase += 2.0 * math.pi * freq / sample_rate
        if wave == "square":
            raw = 1.0 if math.sin(phase) >= 0.0 else -1.0
        elif wave == "triangle":
            raw = (2.0 / math.pi) * math.asin(math.sin(phase))
        else:
            raw = math.sin(phase)
        env = min(1.0, i / max(1.0, count * 0.06)) * (1.0 - t) ** 1.3
        out.append(raw * env)
    return out


def _noise_thud(
    duration: float = 0.34,
    sample_rate: int = config.AUDIO_SAMPLE_RATE,
) -> list[float]:
    """Vygeneruje komické žuchnutí do sněhu (nízký tón + šum)."""
    rng = random.Random(42)
    count = max(1, int(sample_rate * duration))
    phase = 0.0
    out: list[float] = []
    for i in range(count):
        t = i / count
        freq = 135.0 * (1.0 - 0.65 * t)
        phase += 2.0 * math.pi * freq / sample_rate
        thump = math.sin(phase) * (1.0 - t) ** 1.8
        crunch = (rng.uniform(-1.0, 1.0)) * (1.0 - t) ** 2.4 * 0.55
        out.append(max(-1.0, min(1.0, thump * 0.75 + crunch)))
    return out


def _melody_buffer(notes: list[tuple[float, float]]) -> list[float]:
    """Spojí sekvenci dvojic ``(frekvence_Hz, délka_s)`` do veselé melodie."""
    out: list[float] = []
    for freq, dur in notes:
        if freq <= 0.0:
            out.extend([0.0] * int(config.AUDIO_SAMPLE_RATE * dur))
        else:
            out.extend(_tone_wave(freq, freq, dur, wave="triangle"))
    return out


class SoundEffects:
    """Správce procedurálně generovaných zvuků přes ``pygame.mixer.Sound``."""

    def __init__(self, enabled: bool = config.ENABLE_AUDIO) -> None:
        self.enabled = False
        self._sounds: dict[str, pygame.mixer.Sound] = {}
        if not enabled:
            return

        try:
            if not pygame.mixer.get_init():
                pygame.mixer.init(
                    frequency=config.AUDIO_SAMPLE_RATE,
                    size=-16,
                    channels=1,
                    buffer=512,
                )
            self._build_sounds()
            self.enabled = True
        except pygame.error as exc:
            logger.warning("Zvukový výstup není dostupný, hra poběží potichu: %s", exc)
            self.enabled = False

    def _build_sounds(self) -> None:
        tick_pcm = _synthesize_pcm(_tone_wave(440.0, 560.0, 0.045, wave="square"), volume=0.18)
        launch_pcm = _synthesize_pcm(_tone_wave(240.0, 520.0, 0.22, wave="triangle"), volume=0.35)
        crash_pcm = _synthesize_pcm(_noise_thud(0.36), volume=0.52)
        fanfare_pcm = _synthesize_pcm(
            _melody_buffer(
                [
                    (523.25, 0.09),
                    (659.25, 0.09),
                    (783.99, 0.10),
                    (1046.50, 0.26),
                ]
            ),
            volume=0.40,
        )
        win_pcm = _synthesize_pcm(
            _melody_buffer(
                [
                    (659.25, 0.11),
                    (659.25, 0.11),
                    (659.25, 0.20),
                    (659.25, 0.11),
                    (659.25, 0.11),
                    (659.25, 0.20),
                    (659.25, 0.11),
                    (783.99, 0.11),
                    (523.25, 0.14),
                    (587.33, 0.10),
                    (659.25, 0.30),
                ]
            ),
            volume=0.42,
        )

        self._sounds = {
            "tick": pygame.mixer.Sound(buffer=tick_pcm),
            "launch": pygame.mixer.Sound(buffer=launch_pcm),
            "crash": pygame.mixer.Sound(buffer=crash_pcm),
            "fanfare": pygame.mixer.Sound(buffer=fanfare_pcm),
            "win": pygame.mixer.Sound(buffer=win_pcm),
        }

    def play(self, name: str) -> None:
        """Přehraje zvuk podle názvu, pokud je zvuk povolen."""
        if not self.enabled:
            return
        sound = self._sounds.get(name)
        if sound is not None:
            sound.play()


# ---------------------------------------------------------------------------
# Procedurální chunky pixel-art renderer (vše v 480x270 -> dynamický viewport)
# ---------------------------------------------------------------------------
class GameRenderer:
    """Kreslí kompletní hru na interní 480x270 plochu a zvětšuje ji nearest-neighbor."""

    # Barevné styly 4 členů posádky: (x_offset, bunda, šála, čepice, bambule)
    _CREW_STYLES: tuple[
        tuple[int, tuple[int, int, int], tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]],
        ...,
    ] = (
        (13, (196, 56, 62), (242, 198, 72), (238, 236, 224), (204, 58, 64)),
        (22, (58, 118, 184), (206, 62, 66), (52, 144, 86), (248, 249, 255)),
        (31, (54, 138, 86), (236, 242, 252), (186, 56, 86), (242, 198, 72)),
        (40, (142, 74, 158), (82, 184, 174), (230, 166, 58), (248, 249, 255)),
    )

    def __init__(self, screen: pygame.Surface) -> None:
        """Inicializuje renderer, vrstvy pozadí, fonty, sprity a částicový systém."""
        self.screen = screen
        self.world_canvas = pygame.Surface((config.PIXEL_WIDTH, config.PIXEL_HEIGHT))
        self.canvas = pygame.Surface((config.PIXEL_WIDTH, config.PIXEL_HEIGHT))
        self._viewport: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._scaled_canvas: pygame.Surface | None = None
        self._update_viewport()
        self.buttons: dict[str, pygame.Rect] = {}

        # Retro fonty laděné pro interní rozlišení 480x270 (zvětšují se ostře bez rozmazání)
        self.font_title = pygame.font.SysFont("dejavusans,arial,sans", 22, bold=True)
        self.font_heading = pygame.font.SysFont("dejavusans,arial,sans", 15, bold=True)
        self.font_sub = pygame.font.SysFont("dejavusans,arial,sans", 10, bold=True)
        self.font_body = pygame.font.SysFont("dejavusans,arial,sans", 9, bold=False)
        self.font_small = pygame.font.SysFont("dejavusansmono,dejavusans,monospace", 8, bold=True)

        # 3 vrstvy pozadí pro zřetelnou hloubku scény
        self._bg_far = self._build_far_layer()
        self._bg_mid = self._build_mid_layer()
        self._bg_fore = self._build_fore_layer()

        # Statické předkreslené sprity (s 1px tmavým obrysem)
        self._sled_empty_sprite = self._build_sled_sprite(speed=0.0, t=0.0, with_crew=False)
        self._tumble_sprites = self._build_tumble_sprites()

        # Diváci na pláni: (x, y, bunda, čepice, šála, bambule, fáze)
        self._spectators: list[
            tuple[
                int,
                int,
                tuple[int, int, int],
                tuple[int, int, int],
                tuple[int, int, int],
                tuple[int, int, int],
                float,
            ]
        ] = [
            (182, 232, (194, 58, 64), (236, 192, 68), (244, 246, 252), (204, 58, 64), 0.2),
            (204, 235, (62, 118, 178), (204, 58, 64), (238, 192, 68), (248, 249, 255), 1.1),
            (228, 233, (56, 138, 86), (240, 238, 228), (204, 58, 64), (56, 138, 86), 2.3),
            (254, 236, (148, 78, 162), (238, 192, 68), (82, 178, 168), (248, 249, 255), 0.7),
            (284, 234, (214, 118, 52), (52, 136, 86), (244, 246, 252), (238, 192, 68), 1.9),
            (316, 236, (56, 136, 158), (204, 58, 64), (238, 192, 68), (248, 249, 255), 2.8),
            (346, 233, (186, 62, 92), (238, 242, 250), (56, 138, 86), (186, 62, 92), 0.5),
            (380, 236, (66, 134, 78), (238, 192, 68), (204, 58, 64), (248, 249, 255), 1.6),
            (414, 234, (74, 102, 174), (204, 58, 64), (244, 246, 252), (238, 192, 68), 2.5),
            (446, 232, (206, 86, 58), (58, 136, 98), (238, 192, 68), (248, 249, 255), 0.9),
        ]

        # Částice a vizuální zpětná vazba (screen-shake, sledování přechodů)
        self.particles = ParticleSystem()
        self._shake_rng = random.Random(77)
        self._shake_timer: float = 0.0
        self._shake_duration: float = 0.30
        self._last_elapsed: float | None = None
        self._prev_phase: JumpPhase | None = None
        self._prev_state: GameState | None = None
        self._prev_level_idx: int = -1
        self._spark_accum: float = 0.0
        self._kick_dust_accum: float = 0.0

    # -----------------------------------------------------------------------
    # 3 vrstvy pozadí: vzdálené hory -> siluety smrků -> detailní svah s rampou
    # -----------------------------------------------------------------------
    def _build_far_layer(self) -> pygame.Surface:
        """Vrstva 1: gradientní zimní obloha (modrá -> krémová u horizontu), slunce a vzdálené hory."""
        surf = pygame.Surface((config.PIXEL_WIDTH, config.PIXEL_HEIGHT))
        horizon_y = 162

        for y in range(config.PIXEL_HEIGHT):
            if y < horizon_y * 0.48:
                ratio = y / (horizon_y * 0.48)
                col = _lerp_color(config.COLOR_SKY_TOP, config.COLOR_SKY_MID, ratio)
            elif y < horizon_y:
                ratio = (y - horizon_y * 0.48) / (horizon_y * 0.52)
                col = _lerp_color(config.COLOR_SKY_MID, config.COLOR_SKY_BOTTOM, ratio)
            else:
                col = config.COLOR_SKY_BOTTOM
            pygame.draw.line(surf, col, (0, y), (config.PIXEL_WIDTH, y))

        # Zimní slunce v pravém horním rohu s teplým halem
        sun_x, sun_y = 418, 44
        pygame.draw.circle(surf, _lerp_color(config.COLOR_SKY_MID, config.COLOR_SUN_GLOW, 0.45), (sun_x, sun_y), 30)
        pygame.draw.circle(surf, config.COLOR_SUN_GLOW, (sun_x, sun_y), 20)
        pygame.draw.circle(surf, config.COLOR_SUN_CORE, (sun_x, sun_y), 13)

        # Jemné zimní mraky s krémovým vrškem a modro-fialovým spodkem
        clouds = ((86, 44, 34, 9), (218, 36, 42, 10), (324, 58, 30, 8))
        for cx, cy, cw, ch in clouds:
            pygame.draw.ellipse(surf, config.COLOR_SNOW_MID, (cx - cw // 2, cy - ch // 2 + 2, cw, ch))
            pygame.draw.ellipse(surf, config.COLOR_SUN_CORE, (cx - cw // 2 + 2, cy - ch // 2, cw - 4, ch - 2))
            pygame.draw.ellipse(surf, config.COLOR_SUN_CORE, (cx - cw // 4, cy - ch // 2 - 3, cw // 2, ch))

        # Vzdálené zasněžené hory (rozdělené na osvětlený pravý svah a zastíněný levý svah)
        far_peaks = [
            (42, 118, 68),
            (126, 134, 58),
            (198, 102, 78),
            (282, 126, 66),
            (354, 108, 74),
            (438, 122, 72),
        ]
        base_y = 216
        for px, py, half_w in far_peaks:
            # Celý obrys hory (stínová strana vlevo)
            left_poly = [(px, py), (px - half_w, base_y), (px + 4, base_y)]
            right_poly = [(px, py), (px + 4, base_y), (px + half_w, base_y)]
            pygame.draw.polygon(surf, config.COLOR_MOUNTAIN_FAR_SHADOW, left_poly)
            pygame.draw.polygon(surf, config.COLOR_MOUNTAIN_FAR, right_poly)

            # Sněhová čepice (pravá jasná, levá v modro-fialovém stínu)
            cap_h = int((base_y - py) * 0.34)
            cap_w = int(half_w * 0.34)
            pygame.draw.polygon(
                surf,
                config.COLOR_SNOW_SHADOW,
                [(px, py), (px - cap_w, py + cap_h), (px - cap_w // 3, py + cap_h - 4), (px + 1, py + cap_h + 2)],
            )
            pygame.draw.polygon(
                surf,
                config.COLOR_SNOW_BRIGHT,
                [(px, py), (px + 1, py + cap_h + 2), (px + cap_w // 2, py + cap_h - 3), (px + cap_w, py + cap_h)],
            )

        return surf

    def _build_mid_layer(self) -> pygame.Surface:
        """Vrstva 2: střední zasněžené kopce a hustý les ze siluet smrků."""
        surf = pygame.Surface((config.PIXEL_WIDTH, config.PIXEL_HEIGHT), pygame.SRCALPHA)

        # Zvlněné předhůří
        mid_hills = [
            (0, 198),
            (68, 174),
            (142, 196),
            (220, 176),
            (304, 194),
            (386, 178),
            (456, 190),
            (480, 186),
            (480, 270),
            (0, 270),
        ]
        pygame.draw.polygon(surf, config.COLOR_MOUNTAIN_NEAR, mid_hills)
        # Světlejší sněhový hřeben předhůří
        pygame.draw.lines(surf, config.COLOR_SNOW_MID, False, mid_hills[:8], 2)

        # Vzdálenější řada siluet smrků (chladná modrozelená silueta)
        far_spruces = [
            (148, 200, 0.72), (162, 198, 0.85), (178, 202, 0.68), (195, 197, 0.90),
            (212, 201, 0.75), (232, 196, 0.88), (250, 200, 0.70), (268, 198, 0.92),
            (288, 201, 0.78), (308, 197, 0.86), (326, 202, 0.72), (344, 196, 0.95),
            (366, 200, 0.80), (386, 197, 0.88), (408, 201, 0.74), (426, 196, 0.92),
            (448, 199, 0.82), (468, 197, 0.90),
        ]
        for tx, ty, sc in far_spruces:
            self._draw_spruce_silhouette(surf, tx, ty, sc, config.COLOR_PINE_SILHOUETTE, snow_dusted=False)

        # Bližší řada výraznějších smrků se zasněženými větvemi
        near_spruces = [
            (164, 214, 1.00), (186, 218, 0.86), (218, 215, 0.94),
            (256, 219, 0.88), (294, 213, 1.08), (336, 217, 0.92),
            (372, 214, 1.02), (412, 218, 0.90), (442, 212, 1.06),
            (468, 216, 0.95),
        ]
        for tx, ty, sc in near_spruces:
            self._draw_spruce_detailed(surf, tx, ty, sc)

        return surf

    def _draw_spruce_silhouette(
        self,
        surf: pygame.Surface,
        x: int,
        y: int,
        scale: float,
        color: tuple[int, int, int],
        *,
        snow_dusted: bool,
    ) -> None:
        h = int(20 * scale)
        w = int(10 * scale)
        for tier in range(3):
            top_y = y - h + tier * int(5 * scale)
            bot_y = top_y + int(9 * scale)
            hw = max(3, int(w * (0.42 + tier * 0.28)))
            pygame.draw.polygon(surf, color, [(x, top_y), (x - hw, bot_y), (x + hw, bot_y)])
            if snow_dusted:
                pygame.draw.line(surf, config.COLOR_SNOW_MID, (x, top_y), (x + hw - 1, bot_y - 2), 1)

    def _draw_spruce_detailed(self, surf: pygame.Surface, x: int, y: int, scale: float) -> None:
        h = int(24 * scale)
        w = int(12 * scale)
        # Kmen
        pygame.draw.rect(surf, config.COLOR_WOOD_DARK, (x - 2, y - 1, 4, 6))
        pygame.draw.rect(surf, config.COLOR_INK, (x - 2, y - 1, 4, 6), 1)
        # 3 vrstvy větví (levá strana stín, pravá osvětlená + sníh)
        for tier in range(3):
            top_y = y - h + tier * int(6 * scale)
            bot_y = top_y + int(11 * scale)
            hw = max(4, int(w * (0.44 + tier * 0.28)))
            pygame.draw.polygon(surf, config.COLOR_PINE_DARK, [(x, top_y), (x - hw, bot_y), (x, bot_y)])
            pygame.draw.polygon(surf, config.COLOR_PINE_MID, [(x, top_y), (x, bot_y), (x + hw, bot_y)])
            # Zasněžený hřbet na větvích
            pygame.draw.polygon(
                surf,
                config.COLOR_SNOW_BRIGHT,
                [(x, top_y), (x + hw - 1, bot_y - 3), (x + 2, bot_y - 4)],
            )
            pygame.draw.line(surf, config.COLOR_SNOW_SHADOW, (x - hw + 2, bot_y - 2), (x, top_y + 2), 1)

    def _build_fore_layer(self) -> pygame.Surface:
        """Vrstva 3: detailní sněhový svah v popředí a dřevěný můstek s texturovanými prkny."""
        surf = pygame.Surface((config.PIXEL_WIDTH, config.PIXEL_HEIGHT), pygame.SRCALPHA)
        ground_y = int(config.GROUND_Y)

        # Dolní sněhová pláň s vrstvami modro-fialových stínů
        pygame.draw.rect(surf, config.COLOR_SNOW_SHADOW, (0, ground_y - 4, config.PIXEL_WIDTH, 42))
        pygame.draw.rect(surf, config.COLOR_SNOW_MID, (0, ground_y - 11, config.PIXEL_WIDTH, 16))
        pygame.draw.rect(surf, config.COLOR_SNOW_BRIGHT, (0, ground_y - 13, config.PIXEL_WIDTH, 6))

        # Zvlněné sněhové závěje s jasným vrškem a modro-fialovým spodním stínem
        drifts = (
            (172, ground_y - 12, 62, 12),
            (238, ground_y - 10, 74, 12),
            (316, ground_y - 12, 68, 13),
            (392, ground_y - 10, 72, 12),
            (454, ground_y - 12, 58, 12),
        )
        for dx, dy, dw, dh in drifts:
            pygame.draw.ellipse(surf, config.COLOR_SNOW_SHADOW, (dx - dw // 2, dy + 2, dw, dh))
            pygame.draw.ellipse(surf, config.COLOR_SNOW_BRIGHT, (dx - dw // 2, dy - 1, dw, dh - 2))

        # Spodní stín sněhového okraji u hrany obrazovky + drobné vločky/třpyt
        pygame.draw.rect(surf, config.COLOR_SNOW_SHADOW_DEEP, (0, config.PIXEL_HEIGHT - 8, config.PIXEL_WIDTH, 8))
        rng = random.Random(99)
        for _ in range(38):
            sx = rng.randint(6, config.PIXEL_WIDTH - 6)
            sy = rng.randint(ground_y - 6, config.PIXEL_HEIGHT - 10)
            col = config.COLOR_SNOW_BRIGHT if rng.random() < 0.5 else config.COLOR_SNOW_SHADOW_DEEP
            surf.fill(col, (sx, sy, 2, 1))

        # Detailní svah na startu a dřevěný skokanský můstek
        self._draw_ramp_structure(surf)
        return surf

    def _draw_ramp_structure(self, surf: pygame.Surface) -> None:
        """Kreslí zasněžený kopec na startu a detailní dřevěnou konstrukci můstku."""
        ground_y = int(config.GROUND_Y)
        top_y = int(config.RAMP_START_Y) + 6

        # Startovní zasněžený svah vlevo
        start_hill = [
            (0, top_y - 4),
            (int(config.RAMP_START_X) + 5, top_y),
            (int(config.RAMP_START_X) + 22, ground_y),
            (0, ground_y),
        ]
        pygame.draw.polygon(surf, config.COLOR_SNOW_MID, start_hill)
        # Modro-fialový stín podél svahu startovního kopce
        hill_shadow = [
            (0, top_y + 2),
            (int(config.RAMP_START_X) + 3, top_y + 5),
            (int(config.RAMP_START_X) + 17, ground_y),
            (0, ground_y),
        ]
        pygame.draw.polygon(surf, config.COLOR_SNOW_SHADOW, hill_shadow)
        # Horní jasná sněhová vrstva s tmavým 1px obrysem
        pygame.draw.line(surf, config.COLOR_SNOW_BRIGHT, (0, top_y - 4), (int(config.RAMP_START_X) + 5, top_y), 4)
        pygame.draw.line(surf, config.COLOR_SNOW_SHADOW, (0, top_y), (int(config.RAMP_START_X) + 4, top_y + 4), 2)
        pygame.draw.line(surf, config.COLOR_INK, (0, top_y - 6), (int(config.RAMP_START_X) + 5, top_y - 2), 1)

        # Vzorkování křivky rampy
        curve_pts: list[tuple[int, int]] = []
        steps = 28
        for i in range(steps + 1):
            rx, ry, _ = ramp_point(i / steps)
            curve_pts.append((int(round(rx)), int(round(ry)) + 6))

        # 1) Dřevěné podpěry a šikmé výztuhy pod můstkem (s 1px tmavým obrysem)
        post_indices = (5, 11, 17, 22, 27)
        # Nejprve šikmé výztuhy vzadu
        for a, b in zip(post_indices[:-1], post_indices[1:]):
            p1 = curve_pts[a]
            p2 = curve_pts[b]
            x1, y1 = p1[0], p1[1] + 10
            x2, y2 = p2[0], ground_y - 5
            pygame.draw.line(surf, config.COLOR_INK, (x1, y1), (x2, y2), 5)
            pygame.draw.line(surf, config.COLOR_WOOD_DARK, (x1, y1), (x2, y2), 3)
            pygame.draw.line(surf, config.COLOR_WOOD_MID, (x1, y1 - 1), (x2, y2 - 1), 1)
            # Křížová vzpěra pro kratší pravé pole
            if b >= 17:
                pygame.draw.line(surf, config.COLOR_INK, (p1[0], ground_y - 5), (p2[0], p2[1] + 10), 4)
                pygame.draw.line(surf, config.COLOR_WOOD_DARK, (p1[0], ground_y - 5), (p2[0], p2[1] + 10), 2)

        # Svislé nosné sloupy s dřevěnou texturou, hřebíky a obrysem
        for idx in post_indices:
            px, py = curve_pts[idx]
            post_h = max(6, ground_y - py)
            post_rect = pygame.Rect(px - 3, py + 4, 7, post_h - 4)
            # Stín na sněhu u paty sloupu
            pygame.draw.ellipse(surf, config.COLOR_SNOW_SHADOW_DEEP, (px - 6, ground_y - 4, 13, 5))
            pygame.draw.rect(surf, config.COLOR_WOOD_DARK, post_rect)
            pygame.draw.rect(surf, config.COLOR_WOOD_MID, (px - 2, py + 5, 4, max(1, post_h - 6)))
            pygame.draw.rect(surf, config.COLOR_WOOD_LIGHT, (px + 1, py + 5, 2, max(1, post_h - 6)))
            # Vodorovné spáry dřeva / hřebíky
            for ny in range(py + 12, ground_y - 4, 14):
                surf.fill(config.COLOR_WOOD_SEAM, (px - 2, ny, 5, 1))
            pygame.draw.rect(surf, config.COLOR_INK, post_rect, 1)
            # Malá hromádka sněhu kolem paty sloupu
            pygame.draw.ellipse(surf, config.COLOR_SNOW_BRIGHT, (px - 5, ground_y - 6, 11, 5))
            pygame.draw.line(surf, config.COLOR_SNOW_SHADOW, (px - 4, ground_y - 2), (px + 4, ground_y - 2), 1)

        # 2) Dřevěná dráha můstku s texturou jednotlivých prken
        deck_top = [(px, py + 2) for px, py in curve_pts]
        deck_bot = [(px, py + 10) for px, py in curve_pts]
        deck_poly = deck_top + list(reversed(deck_bot))
        pygame.draw.polygon(surf, config.COLOR_WOOD_MID, deck_poly)

        # Světlá horní lišta a tmavá spodní hrana dřeva
        pygame.draw.lines(surf, config.COLOR_WOOD_LIGHT, False, [(px, py + 4) for px, py in curve_pts], 2)
        pygame.draw.lines(surf, config.COLOR_WOOD_DARK, False, [(px, py + 8) for px, py in curve_pts], 2)

        # Textura prken a šroubů podél křivky rampy
        for i in range(1, len(curve_pts) - 1, 2):
            px, py = curve_pts[i]
            pygame.draw.line(surf, config.COLOR_WOOD_SEAM, (px, py + 3), (px, py + 9), 1)
            if i % 4 == 1:
                surf.fill(config.COLOR_WOOD_HIGHLIGHT, (px + 1, py + 5, 2, 1))
                surf.fill(config.COLOR_INK, (px + 2, py + 7, 1, 1))  # hlavička hřebíku

        # Tmavý 1px obrys spodní a koncové hrany dřevěné rampy
        pygame.draw.lines(surf, config.COLOR_INK, False, [(px, py + 10) for px, py in curve_pts], 1)
        lip_x, lip_y = curve_pts[-1]
        pygame.draw.line(surf, config.COLOR_INK, (lip_x, lip_y - 1), (lip_x, lip_y + 10), 1)

        # 3) Vrstva sněhu na rampě s výrazným modro-fialovým stínem na spodní hraně
        snow_top = [(px, py - 2) for px, py in curve_pts]
        snow_mid = [(px, py + 1) for px, py in curve_pts]
        snow_bot = [(px, py + 3) for px, py in curve_pts]
        snow_poly = snow_top + list(reversed(snow_bot))
        pygame.draw.polygon(surf, config.COLOR_SNOW_BRIGHT, snow_poly)
        # Modro-fialový stín na spodní hraně sněhové vrstvy
        pygame.draw.lines(surf, config.COLOR_SNOW_SHADOW, False, snow_mid, 2)
        pygame.draw.lines(surf, config.COLOR_SNOW_SHADOW_DEEP, False, snow_bot, 1)
        # Jemný tmavý obrys horní hrany sněhu pro čitelnost
        pygame.draw.lines(surf, config.COLOR_INK, False, [(px, py - 2) for px, py in curve_pts], 1)

        # 4) Sváteční vlaječky pod hranou můstku s 1px obrysem
        bunting_colors = (config.COLOR_FESTIVE_RED, config.COLOR_FESTIVE_GREEN, config.COLOR_FESTIVE_GOLD)
        for i in range(2, len(curve_pts) - 2, 3):
            bx, by = curve_pts[i]
            tri = [(bx - 3, by + 10), (bx + 3, by + 10), (bx, by + 16)]
            pygame.draw.polygon(surf, bunting_colors[(i // 3) % len(bunting_colors)], tri)
            pygame.draw.polygon(surf, config.COLOR_INK, tri, 1)

    # -----------------------------------------------------------------------
    # Dynamický sprite saní s posádkou (animované šály) a kočkou (uši, ocas)
    # -----------------------------------------------------------------------
    def _build_sled_sprite(self, *, speed: float, t: float, with_crew: bool) -> pygame.Surface:
        """Vytvoří chunky pixel sprite saní s posádkou, vlajícími šálami, kočkou a 1px obrysem."""
        surf = pygame.Surface((66, 36), pygame.SRCALPHA)

        # Dřevěná konstrukce tobogánu (teplé dřevo + textura prken)
        # Spodní ocelová/ledová skluznice
        pygame.draw.line(surf, config.COLOR_SNOW_MID, (7, 30), (52, 30), 2)
        # Dřevěná deska saní
        pygame.draw.rect(surf, config.COLOR_WOOD_DARK, (6, 26, 46, 3))
        pygame.draw.rect(surf, config.COLOR_WOOD_LIGHT, (7, 25, 45, 2))
        pygame.draw.line(surf, config.COLOR_WOOD_HIGHLIGHT, (8, 25), (49, 25), 1)
        # Příčné dřevěné lišty a vzpěry
        for sx in (11, 21, 31, 41, 49):
            surf.fill(config.COLOR_WOOD_SEAM, (sx, 25, 1, 4))
            pygame.draw.line(surf, config.COLOR_WOOD_DARK, (sx, 28), (sx, 30), 1)

        # Zatočená přední příď tobogánu (teplé dřevo se světlým lemem)
        prow_outer = pygame.Rect(45, 16, 14, 14)
        prow_inner = pygame.Rect(46, 17, 12, 12)
        pygame.draw.arc(surf, config.COLOR_WOOD_DARK, prow_outer, -math.pi * 0.45, math.pi * 0.85, 3)
        pygame.draw.arc(surf, config.COLOR_WOOD_LIGHT, prow_inner, -math.pi * 0.35, math.pi * 0.80, 2)
        pygame.draw.circle(surf, config.COLOR_WOOD_HIGHLIGHT, (51, 18), 1)

        if not with_crew:
            return _add_pixel_outline(surf, config.COLOR_INK)

        # Normalizovaná rychlost pro animaci šál a ocasu (0 v klidu -> 1 v letu)
        speed_norm = max(0.0, min(1.0, speed / 260.0))
        wave_freq = 7.0 + speed_norm * 18.0
        wave_amp = 0.7 + speed_norm * 2.2
        scarf_len = int(4 + speed_norm * 5)

        # Posádka v řadě (4 rozlišení pasažéři: unikátní bunda, kulich s bambulí, animovaná šála)
        for idx, (cx, coat, scarf, hat, pom) in enumerate(self._CREW_STYLES):
            coat_shadow = _shade_color(coat, 0.72)
            hat_shadow = _shade_color(hat, 0.78)
            scarf_shadow = _shade_color(scarf, 0.76)

            # Animovaná vlající šála (kreslí se za tělem směrem doleva)
            neck_x = cx - 2
            neck_y = 16
            for seg in range(scarf_len):
                sy_off = int(round(math.sin(t * wave_freq - seg * 0.85 + idx * 1.1) * wave_amp * (seg / max(1, scarf_len))))
                sx = neck_x - seg - 1
                sy = neck_y + sy_off
                if 1 <= sx < 65 and 1 <= sy < 34:
                    col = scarf if seg % 2 == 0 else scarf_shadow
                    surf.fill(col, (sx, sy, 2, 2))

            # Tělo v zimní bundě (se stínovanou zadní hranou)
            pygame.draw.rect(surf, coat, (cx - 3, 16, 7, 9))
            pygame.draw.rect(surf, coat_shadow, (cx - 3, 16, 2, 9))
            # Připoutaná/natažená ruka držící se předchozího jezdce
            pygame.draw.rect(surf, coat, (cx + 3, 19, 3, 2))
            surf.fill(config.COLOR_SNOW_BRIGHT, (cx + 5, 19, 2, 2))  # palčák

            # Šála kolem krku
            pygame.draw.rect(surf, scarf, (cx - 3, 15, 7, 2))

            # Obličej s růžovou tváří a okem
            pygame.draw.rect(surf, config.COLOR_SKIN, (cx - 2, 10, 6, 5))
            surf.fill(config.COLOR_SKIN_BLUSH, (cx + 1, 13, 1, 1))
            surf.fill(config.COLOR_INK, (cx + 2, 11, 1, 2))

            # Kulich s lemem a bambulí
            pygame.draw.rect(surf, hat_shadow, (cx - 3, 8, 7, 2))
            pygame.draw.rect(surf, hat, (cx - 2, 6, 6, 3))
            # Bambule nahoře vzadu (lehce se pohupuje při jízdě)
            pom_dy = int(round(math.sin(t * wave_freq * 0.7 + idx) * (0.4 + speed_norm * 0.7)))
            pygame.draw.rect(surf, pom, (cx - 3, 4 + pom_dy, 3, 3))

        # Kočka na přídi saní: zrzavý kocour s jasnýma ušima, pruhy a vlnícím se ocasem
        cat_x = 49
        cat_y = 18
        # Animovaný zvednutý ocásek za kočkou
        tail_sway = int(round(math.sin(t * (6.0 + speed_norm * 10.0)) * (1.2 + speed_norm * 1.4)))
        tail_pts = [
            (cat_x - 2, cat_y + 2),
            (cat_x - 4, cat_y - 1),
            (cat_x - 5 + tail_sway // 2, cat_y - 5),
            (cat_x - 3 + tail_sway, cat_y - 7),
        ]
        pygame.draw.lines(surf, config.COLOR_CAT_ORANGE, False, tail_pts, 2)
        surf.fill(config.COLOR_SNOW_BRIGHT, (tail_pts[-1][0], tail_pts[-1][1], 2, 2))  # bílá špička ocasu

        # Tělo kočky a pruhy
        pygame.draw.rect(surf, config.COLOR_CAT_ORANGE, (cat_x - 2, cat_y + 1, 7, 6))
        surf.fill(config.COLOR_CAT_STRIPE, (cat_x - 1, cat_y + 2, 1, 3))
        surf.fill(config.COLOR_CAT_STRIPE, (cat_x + 1, cat_y + 2, 1, 3))
        surf.fill(config.COLOR_SNOW_BRIGHT, (cat_x + 3, cat_y + 4, 2, 2))  # bílá náprsenka

        # Hlava kočky
        pygame.draw.rect(surf, config.COLOR_CAT_ORANGE, (cat_x + 1, cat_y - 4, 6, 5))
        # Dvě výrazné špičaté uši s růžovým vnitřkem
        pygame.draw.polygon(
            surf,
            config.COLOR_CAT_ORANGE,
            [(cat_x + 1, cat_y - 4), (cat_x + 1, cat_y - 7), (cat_x + 3, cat_y - 4)],
        )
        pygame.draw.polygon(
            surf,
            config.COLOR_CAT_ORANGE,
            [(cat_x + 4, cat_y - 4), (cat_x + 6, cat_y - 7), (cat_x + 6, cat_y - 4)],
        )
        surf.fill(config.COLOR_CAT_EAR_INNER, (cat_x + 2, cat_y - 5, 1, 1))
        surf.fill(config.COLOR_CAT_EAR_INNER, (cat_x + 5, cat_y - 5, 1, 1))
        # Oči a čumáček
        surf.fill(config.COLOR_INK, (cat_x + 5, cat_y - 2, 1, 2))
        surf.fill(config.COLOR_SKIN_BLUSH, (cat_x + 6, cat_y - 1, 1, 1))

        return _add_pixel_outline(surf, config.COLOR_INK)

    def _build_tumble_sprites(self) -> dict[str, pygame.Surface]:
        """Malé rozkutálené sprity posádky a kočky při pádu s 1px tmavým obrysem."""
        sprites: dict[str, pygame.Surface] = {}
        for idx, (_, coat, scarf, hat, pom) in enumerate(self._CREW_STYLES):
            s = pygame.Surface((14, 16), pygame.SRCALPHA)
            # Nohy a ruce roztažené v letu
            pygame.draw.line(s, config.COLOR_INK, (5, 12), (3, 15), 2)
            pygame.draw.line(s, config.COLOR_INK, (8, 12), (10, 15), 2)
            pygame.draw.line(s, coat, (4, 8), (1, 6), 2)
            pygame.draw.line(s, coat, (9, 8), (12, 6), 2)
            # Bunda + šála
            pygame.draw.rect(s, coat, (4, 7, 6, 6))
            pygame.draw.rect(s, scarf, (3, 6, 8, 2))
            # Hlava + kulich s bambulí
            pygame.draw.rect(s, config.COLOR_SKIN, (4, 3, 6, 4))
            s.fill(config.COLOR_INK, (6, 4, 1, 1))
            s.fill(config.COLOR_INK, (8, 4, 1, 1))
            pygame.draw.rect(s, hat, (3, 1, 8, 3))
            pygame.draw.rect(s, pom, (6, 0, 2, 2))
            sprites[f"crew{idx}"] = _add_pixel_outline(s, config.COLOR_INK)

        # Rozkutálená kočka
        cat = pygame.Surface((14, 14), pygame.SRCALPHA)
        pygame.draw.line(cat, config.COLOR_CAT_ORANGE, (3, 7), (1, 3), 2)
        pygame.draw.rect(cat, config.COLOR_CAT_ORANGE, (3, 6, 7, 5))
        pygame.draw.rect(cat, config.COLOR_CAT_ORANGE, (5, 3, 6, 4))
        cat.fill(config.COLOR_CAT_ORANGE, (5, 1, 2, 2))
        cat.fill(config.COLOR_CAT_ORANGE, (9, 1, 2, 2))
        cat.fill(config.COLOR_INK, (9, 4, 1, 1))
        cat.fill(config.COLOR_CAT_STRIPE, (5, 7, 1, 3))
        sprites["cat"] = _add_pixel_outline(cat, config.COLOR_INK)
        return sprites

    # -----------------------------------------------------------------------
    # Synchronizace efektů se stavem simulace (bez zásahu do game.py)
    # -----------------------------------------------------------------------
    def _sync_effects(self, game: TobogganGame) -> None:
        """Vypočítá dt z ``game.elapsed_time`` a spouští částice i screen-shake."""
        if self._last_elapsed is None:
            dt = 1.0 / config.FPS
        else:
            dt = max(0.0, min(0.05, game.elapsed_time - self._last_elapsed))
        self._last_elapsed = game.elapsed_time

        level = game.current_level
        level_changed = game.level_index != self._prev_level_idx
        phase_changed = game.phase != self._prev_phase
        state_changed = game.state != self._prev_state

        # Přepnutí kola nebo návrat do READY
        if level_changed or (phase_changed and game.phase == JumpPhase.READY):
            self.particles.clear_transient()
            if level_changed:
                if level.flaming:
                    ry = level.hoop_radius
                    rx = max(7, int(ry * 0.36))
                    self.particles.prewarm_hoop_fire(level.hoop_x, level.hoop_y, rx, ry)
                else:
                    self.particles.clear_fire()

        # Přechod do CRASHING -> 0.3 s screen-shake + hustý oblak sněhu v místě dopadu
        if phase_changed and game.phase == JumpPhase.CRASHING:
            self._shake_timer = self._shake_duration
            self.particles.spawn_crash_snow_cloud(game.sled.x, game.sled.y)

        # Přechod do CELEBRATING -> konfety + zimní jiskry při průletu obručí
        if phase_changed and game.phase == JumpPhase.CELEBRATING:
            self.particles.spawn_hoop_celebration(
                level.hoop_x,
                level.hoop_y,
                is_bonus=level.is_bonus,
            )

        # Průběžné jiskry od skluznic během rozjezdu po rampě
        if game.state == GameState.PLAY and game.phase == JumpPhase.SLIDING:
            self._spark_accum += dt * (28.0 + game.power * 34.0)
            while self._spark_accum >= 1.0:
                self._spark_accum -= 1.0
                rad = math.radians(game.sled.angle_deg)
                tail_x = game.sled.x - math.cos(rad) * 14.0
                tail_y = game.sled.y - math.sin(rad) * 14.0 + 3.0
                self.particles.spawn_runner_sparks(
                    tail_x,
                    tail_y,
                    game.sled.angle_deg,
                    intensity=0.5 + game.power * 0.7,
                )
        elif (
            game.state == GameState.PLAY
            and game.phase == JumpPhase.CELEBRATING
            and game.sled.y >= config.GROUND_Y - 7.5
            and abs(game.sled.vx) > 25.0
        ):
            self._spark_accum += dt * 24.0
            while self._spark_accum >= 1.0:
                self._spark_accum -= 1.0
                self.particles.spawn_runner_sparks(
                    game.sled.x - 12.0,
                    game.sled.y + 4.0,
                    0.0,
                    intensity=0.6,
                )
        else:
            self._spark_accum = 0.0

        # Průběžné drobné sněhové jiskry od kmitajících nohou pushera při nabíjení
        if game.state == GameState.PLAY and game.phase == JumpPhase.CHARGING and game.power > 0.25:
            self._kick_dust_accum += dt * (4.0 + game.power * 16.0)
            while self._kick_dust_accum >= 1.0:
                self._kick_dust_accum -= 1.0
                self.particles.spawn_pusher_kick_dust(
                    config.RAMP_START_X - 24.0,
                    config.RAMP_START_Y + 5.0,
                )
        else:
            self._kick_dust_accum = 0.0

        # Dynamický oheň na hořící obruči (od 3. kola)
        if level.flaming and game.state in (GameState.PLAY, GameState.SUCCESS, GameState.CRASH, GameState.TITLE):
            ry = level.hoop_radius
            rx = max(7, int(ry * 0.36))
            self.particles.emit_hoop_fire(level.hoop_x, level.hoop_y, rx, ry, dt)
        elif not level.flaming and self.particles.fire:
            self.particles.clear_fire()

        # Oslavné konfety na vítězné obrazovce
        if game.state == GameState.WIN:
            self.particles.spawn_win_sparkle()
        elif state_changed and game.state == GameState.TITLE:
            self.particles.clear_transient()

        # Odpočet screen-shaku
        if self._shake_timer > 0.0:
            self._shake_timer = max(0.0, self._shake_timer - dt)

        self.particles.update(dt)

        self._prev_phase = game.phase
        self._prev_state = game.state
        self._prev_level_idx = game.level_index

    def _current_shake_offset(self) -> tuple[int, int]:
        """Vrátí pixelový posun kamery pro krátký otřes při pádu (0.3 s)."""
        if self._shake_timer <= 0.0:
            return 0, 0
        progress = self._shake_timer / self._shake_duration
        amp = max(1, int(round(5.0 * progress)))
        return self._shake_rng.randint(-amp, amp), self._shake_rng.randint(-amp, amp)

    # -----------------------------------------------------------------------
    # Dynamický viewport a mapování souřadnic okna <-> plátna (480x270)
    # -----------------------------------------------------------------------
    def set_screen(self, screen: pygame.Surface) -> None:
        """Aktualizuje cílový display surface po změně velikosti okna nebo fullscreenu."""
        self.screen = screen
        self._update_viewport()

    def _update_viewport(self) -> None:
        """Vypočítá vycentrovaný 16:9 viewport uvnitř aktuálních rozměrů okna."""
        win_w, win_h = self.screen.get_size()
        if win_w <= 0 or win_h <= 0:
            return
        scale = min(win_w / config.PIXEL_WIDTH, win_h / config.PIXEL_HEIGHT)
        view_w = max(1, int(round(config.PIXEL_WIDTH * scale)))
        view_h = max(1, int(round(config.PIXEL_HEIGHT * scale)))
        view_x = (win_w - view_w) // 2
        view_y = (win_h - view_h) // 2
        new_viewport = pygame.Rect(view_x, view_y, view_w, view_h)
        if new_viewport != self._viewport or self._scaled_canvas is None:
            self._viewport = new_viewport
            self._scaled_canvas = pygame.Surface(self._viewport.size, 0, self.canvas)

    def screen_to_canvas(self, pos: tuple[int, int]) -> tuple[int, int] | None:
        """Převede souřadnice v okně na logické souřadnice plátna 480x270."""
        self._update_viewport()
        if self._viewport.width <= 0 or self._viewport.height <= 0:
            return None
        if not self._viewport.collidepoint(pos):
            return None
        cx = int((pos[0] - self._viewport.left) * config.PIXEL_WIDTH / self._viewport.width)
        cy = int((pos[1] - self._viewport.top) * config.PIXEL_HEIGHT / self._viewport.height)
        return (
            max(0, min(config.PIXEL_WIDTH - 1, cx)),
            max(0, min(config.PIXEL_HEIGHT - 1, cy)),
        )

    # -----------------------------------------------------------------------
    # Hlavní vykreslovací metoda
    # -----------------------------------------------------------------------
    def render(self, game: TobogganGame, worker_status_text: str, worker_running: bool) -> None:
        """Vykreslí kompletní hru v 480x270 a na konci zvětší do aktuálního viewportu."""
        self.buttons.clear()
        self._sync_effects(game)

        # 1) Scéna světa na world_canvas (480x270)
        self._render_world(game)

        # 2) Přenos na hlavní canvas s případným screen-shakem (UI zůstává stabilní)
        sx, sy = self._current_shake_offset()
        if sx != 0 or sy != 0:
            self.canvas.fill(config.COLOR_SKY_TOP)
            self.canvas.blit(self.world_canvas, (sx, sy))
        else:
            self.canvas.blit(self.world_canvas, (0, 0))

        # 3) Retro HUD a dialogy vykreslené přímo do 480x270 plátna
        if game.state == GameState.TITLE:
            self._render_title_overlay(game)
        elif game.state == GameState.ABOUT:
            self._render_about_overlay()
        elif game.state == GameState.PLAY:
            self._render_play_hud(game)
        elif game.state == GameState.SUCCESS:
            self._render_play_hud(game)
            self._render_success_overlay(game)
        elif game.state == GameState.CRASH:
            self._render_play_hud(game)
            self._render_crash_overlay(game)
        elif game.state == GameState.WIN:
            self._render_win_overlay(game)

        # 4) Kompaktní stavový řádek workeru v pravém dolním rohu
        self._render_worker_badge(worker_status_text, worker_running)

        # 5) Jediné finální nearest-neighbor zvětšení 480x270 do vycentrovaného 16:9 viewportu
        win_w, win_h = self.screen.get_size()
        if win_w <= 0 or win_h <= 0:
            return
        self._update_viewport()
        if self._scaled_canvas is None:
            return
        if self._viewport.size != (win_w, win_h) or self._viewport.topleft != (0, 0):
            self.screen.fill(config.COLOR_INK)
        pygame.transform.scale(self.canvas, self._viewport.size, self._scaled_canvas)
        self.screen.blit(self._scaled_canvas, self._viewport.topleft)

    def _render_world(self, game: TobogganGame) -> None:
        """Složí 3 vrstvy pozadí, 2 vrstvy sněhu, postavy, obruč s ohněm a částice."""
        surf = self.world_canvas
        level = game.current_level

        # Vrstva 1: Obloha + vzdálené hory
        surf.blit(self._bg_far, (0, 0))

        # Zadní vrstva padajícího sněhu (pomalé drobné vločky v dálce)
        self.particles.draw_snow_back(surf)

        # Vrstva 2: Střední kopce a siluety smrků
        surf.blit(self._bg_mid, (0, 0))

        # Vrstva 3: Detailní svah s rampou a sněhová pláň v popředí
        surf.blit(self._bg_fore, (0, 0))

        # Diváci u svahu
        self._draw_spectators(surf, game)

        # Zadní polovina obruče + stojan + zadní částice ohně
        self._draw_hoop_stand_and_back(surf, level)

        # Pusher za saněmi nahoře na rampě
        self._draw_pusher(surf, game)

        # Saně + posádka (nebo převrácené saně + rozkutálená posádka při pádu)
        self._draw_sled_and_crew(surf, game)

        # Přední polovina obruče + přední částice ohně (saně prolétají středem)
        self._draw_hoop_front(surf, level)

        # Částice efektů (jiskry od skluznic, oblak sněhu při pádu, konfety a hvězdičky)
        self.particles.draw_effects(surf)

        # Přední vrstva padajícího sněhu (větší a rychlejší vločky)
        self.particles.draw_snow_front(surf)

    # -----------------------------------------------------------------------
    # Postavy: Pusher, Saně s posádkou, Diváci
    # -----------------------------------------------------------------------
    def _draw_pusher(self, surf: pygame.Surface, game: TobogganGame) -> None:
        """Kreslí pushera: při držení GO se naklání dopředu a kmitá nohama dle síly."""
        base_x = int(config.RAMP_START_X) - 28
        base_y = int(config.RAMP_START_Y) + 5
        t = game.elapsed_time

        charging = game.phase == JumpPhase.CHARGING
        strain = game.pusher_strain if charging else (0.15 if game.phase == JumpPhase.READY else 0.0)
        power = game.power if charging else 0.0

        # Naklonění a frekvence kmitání nohou rostou s aktuální silou
        lean = int(round(strain * 5.0))
        kick_freq = 12.0 + power * 28.0
        leg_swing = math.sin(t * kick_freq) * (2.5 + power * 3.5) if charging else 0.0
        bob_y = -abs(int(round(math.sin(t * kick_freq) * (0.8 + power * 1.2)))) if charging else 0
        jitter_x = int(round(math.sin(t * 44.0) * 1.0)) if charging and power > 0.65 else 0

        # Stín pod nohama pushera na sněhu
        pygame.draw.ellipse(surf, config.COLOR_SNOW_SHADOW_DEEP, (base_x - 5 + lean, base_y - 1, 14, 4))

        spr = pygame.Surface((32, 32), pygame.SRCALPHA)
        cx, cy = 12, 26  # kotva u bot

        # Kmitající nohy (při nabíjení aktivní rozběh na místě)
        left_foot_x = int(round(cx - 3 + leg_swing))
        left_foot_y = cy - max(0, int(round(leg_swing * 0.45)))
        right_foot_x = int(round(cx + 2 - leg_swing))
        right_foot_y = cy - max(0, int(round(-leg_swing * 0.45)))

        hip_x = cx + lean // 2
        hip_y = cy - 6 + bob_y
        pygame.draw.line(spr, config.COLOR_PANEL_BG_BLUE, (hip_x - 1, hip_y), (left_foot_x, left_foot_y), 2)
        pygame.draw.line(spr, config.COLOR_PANEL_BG_BLUE, (hip_x + 1, hip_y), (right_foot_x, right_foot_y), 2)
        # Zimní boty
        spr.fill(config.COLOR_WOOD_DARK, (left_foot_x - 1, left_foot_y - 1, 4, 2))
        spr.fill(config.COLOR_WOOD_DARK, (right_foot_x - 1, right_foot_y - 1, 4, 2))

        # Nakloněný trup v červené zimní bundě
        torso_x = cx - 3 + lean
        torso_y = cy - 15 + bob_y
        pygame.draw.rect(spr, config.COLOR_FESTIVE_RED, (torso_x, torso_y, 8, 9))
        pygame.draw.rect(spr, config.COLOR_FESTIVE_RED_DARK, (torso_x, torso_y, 2, 9))
        # Bílý kožíškový lem dole
        pygame.draw.rect(spr, config.COLOR_SNOW_BRIGHT, (torso_x, torso_y + 7, 8, 2))

        # Vlající zelená šála
        scarf_wave = int(round(math.sin(t * (10.0 + power * 18.0)) * (1.0 + power * 1.5)))
        pygame.draw.rect(spr, config.COLOR_FESTIVE_GREEN, (torso_x, torso_y, 8, 2))
        pygame.draw.line(
            spr,
            config.COLOR_FESTIVE_GREEN,
            (torso_x, torso_y + 1),
            (torso_x - 5, torso_y + 2 + scarf_wave),
            2,
        )

        # Hlava + výraz + kulich s bambulí
        head_x = torso_x + 2 + (1 if lean >= 3 else 0)
        head_y = torso_y - 6
        pygame.draw.rect(spr, config.COLOR_SKIN, (head_x, head_y, 6, 6))
        spr.fill(config.COLOR_SKIN_BLUSH, (head_x + 3, head_y + 3, 2, 1))
        spr.fill(config.COLOR_INK, (head_x + 4, head_y + 2, 1, 1))
        # Kulich s bambulí
        pygame.draw.rect(spr, config.COLOR_FESTIVE_GREEN_DARK, (head_x - 1, head_y - 2, 8, 2))
        pygame.draw.rect(spr, config.COLOR_FESTIVE_GREEN, (head_x, head_y - 4, 6, 3))
        pygame.draw.rect(spr, config.COLOR_SNOW_BRIGHT, (head_x - 2, head_y - 5, 3, 3))

        # Ruce — při READY/CHARGING tlačí saně, po startu mává
        shoulder_x = torso_x + 6
        shoulder_y = torso_y + 2
        if game.phase in (JumpPhase.READY, JumpPhase.CHARGING):
            arm_tip_x = min(30, shoulder_x + 7 + lean // 2)
            arm_tip_y = torso_y + 3
            pygame.draw.line(spr, config.COLOR_FESTIVE_RED, (shoulder_x, shoulder_y), (arm_tip_x, arm_tip_y), 2)
            pygame.draw.rect(spr, config.COLOR_SNOW_BRIGHT, (arm_tip_x - 1, arm_tip_y - 1, 3, 3))
        else:
            wave_y = torso_y - 8 + int(round(math.sin(t * 14.0) * 3.0))
            pygame.draw.line(spr, config.COLOR_FESTIVE_RED, (shoulder_x, shoulder_y), (shoulder_x + 5, wave_y), 2)
            pygame.draw.rect(spr, config.COLOR_SNOW_BRIGHT, (shoulder_x + 4, wave_y - 1, 3, 3))

        outlined = _add_pixel_outline(spr, config.COLOR_INK)
        surf.blit(outlined, (base_x - cx - 1 + jitter_x, base_y - cy - 1))

        # Malé čárky námahy u hlavy při vysokém nabití
        if charging and power > 0.72:
            if int(t * 14.0) % 2 == 0:
                ex = base_x + lean + 6
                ey = base_y - 24
                surf.fill(config.COLOR_FESTIVE_GOLD, (ex, ey, 2, 1))
                surf.fill(config.COLOR_SNOW_BRIGHT, (ex + 3, ey - 2, 1, 2))

    def _draw_sled_and_crew(self, surf: pygame.Surface, game: TobogganGame) -> None:
        """Kreslí saně s animovanou posádkou (nebo rozházené kusy při pádu)."""
        if game.phase == JumpPhase.CRASHING or game.state == GameState.CRASH:
            # Stín pod převrácenými saněmi
            pygame.draw.ellipse(
                surf,
                config.COLOR_SNOW_SHADOW_DEEP,
                (int(game.sled.x) - 24, int(config.GROUND_Y) - 6, 48, 7),
            )
            flipped = pygame.transform.rotate(self._sled_empty_sprite, 155)
            rect = flipped.get_rect(center=(int(game.sled.x), int(game.sled.y)))
            surf.blit(flipped, rect)

            for piece in game.tumble_pieces:
                spr = self._tumble_sprites.get(piece.kind)
                if spr is not None:
                    # Stín každého rozkutáleného člena na sněhu
                    pygame.draw.ellipse(
                        surf,
                        config.COLOR_SNOW_SHADOW_DEEP,
                        (int(piece.x) - 5, int(config.GROUND_Y) - 4, 10, 4),
                    )
                    rot = pygame.transform.rotate(spr, piece.angle)
                    r = rot.get_rect(center=(int(piece.x), int(piece.y)))
                    surf.blit(rot, r)
            return

        # Výpočet efektivní rychlosti pro animaci šál a ocasu kočky
        if game.phase == JumpPhase.SLIDING:
            eff_speed = 90.0 + game.power * 150.0
        elif game.phase in (JumpPhase.FLYING, JumpPhase.CELEBRATING):
            eff_speed = math.hypot(game.sled.vx, game.sled.vy)
        else:
            eff_speed = 18.0 if game.phase == JumpPhase.CHARGING else 8.0

        # Lehké chvění saní při nabíjení (čím vyšší power, tím citelnější vibrace)
        jitter_x = 0
        jitter_y = 0
        push_shift = 0
        if game.phase == JumpPhase.CHARGING:
            push_shift = int(round(game.pusher_strain * 2.5))
            if game.power > 0.25:
                vib_freq = 32.0 + game.power * 40.0
                amp = 0.6 + game.power * 1.1
                jitter_x = int(round(math.sin(game.elapsed_time * vib_freq) * amp))
                jitter_y = int(round(math.cos(game.elapsed_time * vib_freq * 1.3) * (amp * 0.6)))

        # Stín pod saněmi na zemi při letu i dojezdu
        if game.sled.x > config.RAMP_LIP_X - 4:
            height_above_ground = max(0.0, config.GROUND_Y - game.sled.y)
            shadow_w = max(14, int(46 - height_above_ground * 0.22))
            pygame.draw.ellipse(
                surf,
                config.COLOR_SNOW_SHADOW_DEEP,
                (int(game.sled.x) - shadow_w // 2, int(config.GROUND_Y) - 5, shadow_w, 5),
            )

        sled_sprite = self._build_sled_sprite(speed=eff_speed, t=game.elapsed_time, with_crew=True)
        rotated = pygame.transform.rotate(sled_sprite, -game.sled.angle_deg)
        rect = rotated.get_rect(
            center=(int(game.sled.x) + push_shift + jitter_x, int(game.sled.y) - 7 + jitter_y)
        )
        surf.blit(rotated, rect)

    def _draw_spectators(self, surf: pygame.Surface, game: TobogganGame) -> None:
        """Kreslí diváky u svahu: při čekání přešlapují, při úspěchu koordinovaně skáčou a mávají."""
        cheering = game.spectators_cheering or game.state in (GameState.SUCCESS, GameState.WIN)
        t = game.elapsed_time

        for idx, (sx, sy, coat, hat, scarf, pom, phase) in enumerate(self._spectators):
            # Modro-fialový stín pod divákem
            pygame.draw.ellipse(surf, config.COLOR_SNOW_SHADOW_DEEP, (sx - 6, sy + 2, 12, 4))

            if cheering:
                # Koordinovaný oslavný výskok ve vlně a mávání rukama
                jump_wave = abs(math.sin(t * 10.5 - idx * 0.32))
                bounce = int(round(jump_wave * 6.0))
                left_leg_lift = 1 if bounce > 2 else 0
                right_leg_lift = 1 if bounce > 2 else 0
                sway = 0
                arm_wave = int(round(math.sin(t * 18.0 + idx * 0.5) * 2.0))
            else:
                # Přešlapování na místě v zimě (střídavě zvedají levou/pravou nohu)
                shuffle_sin = math.sin(t * 4.4 + phase)
                bounce = 1 if abs(shuffle_sin) > 0.72 else 0
                left_leg_lift = 2 if shuffle_sin > 0.45 else 0
                right_leg_lift = 2 if shuffle_sin < -0.45 else 0
                sway = 1 if shuffle_sin > 0.5 else (-1 if shuffle_sin < -0.5 else 0)
                arm_wave = 0

            spr = pygame.Surface((20, 24), pygame.SRCALPHA)
            cx, cy = 10, 20

            # Nohy
            pygame.draw.line(spr, config.COLOR_PANEL_BG_BLUE, (cx - 2, cy - 4), (cx - 2, cy - left_leg_lift), 2)
            pygame.draw.line(spr, config.COLOR_PANEL_BG_BLUE, (cx + 2, cy - 4), (cx + 2, cy - right_leg_lift), 2)

            # Bunda se stínováním + šála
            bx = cx - 4 + sway
            by = cy - 11
            pygame.draw.rect(spr, coat, (bx, by, 8, 7))
            pygame.draw.rect(spr, _shade_color(coat, 0.75), (bx, by, 2, 7))
            pygame.draw.rect(spr, scarf, (bx, by, 8, 2))

            # Hlava + barevný kulich s bambulí
            pygame.draw.rect(spr, config.COLOR_SKIN, (bx + 2, by - 5, 5, 5))
            spr.fill(config.COLOR_INK, (bx + 3, by - 3, 1, 1))
            spr.fill(config.COLOR_INK, (bx + 5, by - 3, 1, 1))
            pygame.draw.rect(spr, hat, (bx + 1, by - 8, 7, 3))
            pygame.draw.rect(spr, pom, (bx + 3, by - 10, 3, 2))

            # Ruce — při oslavě vysoko nad hlavou a mávají, jinak u těla
            if cheering:
                pygame.draw.line(spr, coat, (bx, by + 2), (bx - 4, by - 6 + arm_wave), 2)
                pygame.draw.line(spr, coat, (bx + 7, by + 2), (bx + 11, by - 6 - arm_wave), 2)
                spr.fill(config.COLOR_SNOW_BRIGHT, (bx - 4, by - 7 + arm_wave, 2, 2))
                spr.fill(config.COLOR_SNOW_BRIGHT, (bx + 10, by - 7 - arm_wave, 2, 2))
            else:
                pygame.draw.line(spr, coat, (bx, by + 2), (bx - 2, by + 6), 2)
                pygame.draw.line(spr, coat, (bx + 7, by + 2), (bx + 9, by + 6), 2)

            outlined = _add_pixel_outline(spr, config.COLOR_INK)
            surf.blit(outlined, (sx - cx - 1, sy - cy + 2 - bounce))

    # -----------------------------------------------------------------------
    # Obruč (zadní a přední oblouk s 1px tmavým obrysem + částicový oheň)
    # -----------------------------------------------------------------------
    def _draw_hoop_stand_and_back(self, surf: pygame.Surface, level: LevelSpec) -> None:
        """Kreslí candy-cane stojan, zadní oblouk obruče a zadní částice ohně."""
        hx, hy = int(level.hoop_x), int(level.hoop_y)
        ry = level.hoop_radius
        rx = max(7, int(ry * 0.36))

        # Stín a sněhová hromádka u paty stojanu
        pole_top = hy + ry - 1
        pole_bottom = int(config.GROUND_Y) - 2
        if pole_bottom > pole_top:
            pygame.draw.ellipse(surf, config.COLOR_SNOW_SHADOW_DEEP, (hx - 8, pole_bottom - 3, 17, 6))
            pygame.draw.rect(surf, config.COLOR_SNOW_BRIGHT, (hx - 2, pole_top, 5, pole_bottom - pole_top))
            for sy in range(pole_top, pole_bottom, 8):
                pygame.draw.rect(
                    surf,
                    config.COLOR_FESTIVE_RED,
                    (hx - 2, sy, 5, min(4, pole_bottom - sy)),
                )
            # Stínovaná levá hrana tyče + 1px obrys
            pygame.draw.line(surf, config.COLOR_SNOW_SHADOW, (hx - 1, pole_top), (hx - 1, pole_bottom), 1)
            pygame.draw.rect(surf, config.COLOR_INK, (hx - 3, pole_top, 7, pole_bottom - pole_top), 1)
            pygame.draw.ellipse(surf, config.COLOR_SNOW_BRIGHT, (hx - 6, pole_bottom - 5, 13, 5))

        # Zadní oblouk obruče (tmavý 1px obrys vně i uvnitř)
        ring_rect = pygame.Rect(hx - rx, hy - ry, rx * 2, ry * 2)
        ring_color = (
            config.COLOR_FESTIVE_GOLD
            if level.is_bonus
            else ((138, 54, 38) if level.flaming else config.COLOR_FESTIVE_RED_DARK)
        )
        pygame.draw.arc(surf, config.COLOR_INK, ring_rect.inflate(2, 2), math.pi * 0.5, math.pi * 1.5, 5)
        pygame.draw.arc(surf, ring_color, ring_rect, math.pi * 0.5, math.pi * 1.5, 3)

        if level.flaming:
            self.particles.draw_hoop_fire(surf, front=False)

    def _draw_hoop_front(self, surf: pygame.Surface, level: LevelSpec) -> None:
        """Kreslí přední oblouk obruče (přes prolétající saně) a přední oheň."""
        hx, hy = int(level.hoop_x), int(level.hoop_y)
        ry = level.hoop_radius
        rx = max(7, int(ry * 0.36))

        ring_rect = pygame.Rect(hx - rx, hy - ry, rx * 2, ry * 2)
        ring_color = (
            config.COLOR_FESTIVE_GOLD
            if level.is_bonus
            else ((196, 72, 40) if level.flaming else config.COLOR_FESTIVE_RED)
        )
        pygame.draw.arc(surf, config.COLOR_INK, ring_rect.inflate(2, 2), -math.pi * 0.5, math.pi * 0.5, 5)
        pygame.draw.arc(surf, ring_color, ring_rect, -math.pi * 0.5, math.pi * 0.5, 3)

        # Detail prstence: bílé zimní pruhy nebo zlatý lesk u bonusu
        if not level.flaming and not level.is_bonus:
            for deg in (-55, 0, 55):
                ang = math.radians(deg)
                px = int(hx + math.cos(ang) * rx)
                py = int(hy + math.sin(ang) * ry)
                surf.fill(config.COLOR_SNOW_BRIGHT, (px - 1, py - 1, 3, 3))
        elif level.is_bonus:
            for deg in (-45, 15, 65):
                ang = math.radians(deg)
                px = int(hx + math.cos(ang) * rx)
                py = int(hy + math.sin(ang) * ry)
                surf.fill(config.COLOR_SUN_CORE, (px, py, 2, 2))

        if level.flaming:
            self.particles.draw_hoop_fire(surf, front=True)

    # -----------------------------------------------------------------------
    # Retro UI a HUD prvky (vše vykreslováno na 480x270 canvas)
    # -----------------------------------------------------------------------
    def _draw_text(
        self,
        font: pygame.font.Font,
        text: str,
        pos: tuple[int, int],
        color: tuple[int, int, int],
        *,
        align: str = "topleft",
        shadow: bool = True,
        shadow_color: tuple[int, int, int] = config.COLOR_INK,
    ) -> pygame.Rect:
        """Kreslí ostrý pixelový text s 1px tmavým stínem (drop shadow) pro čitelnost."""
        main_surf = font.render(text, False, color)
        rect = main_surf.get_rect(**{align: pos})
        if shadow:
            sh_surf = font.render(text, False, shadow_color)
            self.canvas.blit(sh_surf, rect.move(1, 1))
        self.canvas.blit(main_surf, rect)
        return rect

    def _draw_snow_cap(self, rect: pygame.Rect, *, thickness: int = 4) -> None:
        """Nakreslí chunky sněhovou čepici na horní hranu zimní cedule nebo tlačítka."""
        x0, y0, w = rect.left, rect.top, rect.width
        # Zvlněný profil sněhové pokrývky + přesah na rozích
        pts_top = [
            (x0 - 1, y0 + 2),
            (x0, y0 - 2),
            (x0 + max(4, w // 6), y0 - 3),
            (x0 + w // 2, y0 - 2),
            (x0 + w - max(4, w // 6), y0 - 3),
            (x0 + w, y0 - 2),
            (x0 + w + 1, y0 + 2),
        ]
        # Spodní zvlněný okraj s malými převisy
        lumps = max(3, w // 22)
        pts_bot: list[tuple[int, int]] = []
        for i in range(lumps, -1, -1):
            lx = x0 + int((w * i) / lumps)
            drop = thickness + (2 if i in (0, lumps) else (1 if i % 2 == 1 else -1))
            pts_bot.append((lx, y0 + drop))

        poly = pts_top + pts_bot
        # 1px tmavý obrys kolem sněhové čepice
        pygame.draw.polygon(self.canvas, config.COLOR_SNOW_BRIGHT, poly)
        # Modro-fialový stín na spodní hraně sněhové čepice
        pygame.draw.lines(self.canvas, config.COLOR_SNOW_SHADOW, False, pts_bot, 2)
        pygame.draw.polygon(self.canvas, config.COLOR_INK, poly, 1)

        # Dva malé převislé kapičky/sněhové rampouchy u větších cedulí
        if w >= 80:
            for ix in (x0 + 12, x0 + w - 15):
                pygame.draw.line(self.canvas, config.COLOR_INK, (ix, y0 + thickness + 1), (ix, y0 + thickness + 4), 3)
                pygame.draw.line(self.canvas, config.COLOR_SNOW_BRIGHT, (ix, y0 + thickness + 1), (ix, y0 + thickness + 3), 1)

    def _draw_winter_sign(
        self,
        rect: pygame.Rect,
        *,
        style: str = "wood",
        accent: tuple[int, int, int] | None = None,
        snow_cap: bool = True,
    ) -> None:
        """Orámuje panel nebo dialog jako zimní ceduli (dřevěný/modrý rám + sněhová čepice)."""
        # Stín cedule
        pygame.draw.rect(self.canvas, config.COLOR_INK, rect.move(2, 2))

        if style == "wood":
            frame_bg = config.COLOR_WOOD_MID
            frame_hi = config.COLOR_WOOD_HIGHLIGHT
            frame_lo = config.COLOR_WOOD_DARK
            inner_bg = config.COLOR_PANEL_BG_BLUE
        else:
            frame_bg = config.COLOR_PANEL_BG_BLUE_LIGHT
            frame_hi = config.COLOR_SKY_MID
            frame_lo = config.COLOR_PANEL_BG_BLUE
            inner_bg = config.COLOR_PANEL_BG_BLUE

        # Vnější rámeček cedule
        pygame.draw.rect(self.canvas, frame_bg, rect)
        pygame.draw.line(self.canvas, frame_hi, rect.topleft, (rect.right - 1, rect.top), 1)
        pygame.draw.line(self.canvas, frame_hi, rect.topleft, (rect.left, rect.bottom - 1), 1)
        pygame.draw.line(self.canvas, frame_lo, (rect.left, rect.bottom - 1), (rect.right - 1, rect.bottom - 1), 1)
        pygame.draw.line(self.canvas, frame_lo, (rect.right - 1, rect.top), (rect.right - 1, rect.bottom - 1), 1)
        pygame.draw.rect(self.canvas, config.COLOR_INK, rect, 1)

        # Vnitřní plocha cedule
        inner = rect.inflate(-6, -6)
        pygame.draw.rect(self.canvas, inner_bg, inner)
        if style == "wood":
            # Jemné vodorovné linie prken / textura uvnitř cedule
            for py in range(inner.top + 8, inner.bottom - 2, 10):
                pygame.draw.line(self.canvas, _shade_color(inner_bg, 0.88), (inner.left + 1, py), (inner.right - 2, py), 1)
        border_col = accent if accent is not None else config.COLOR_INK
        pygame.draw.rect(self.canvas, border_col, inner, 1)

        # Rohové hřebíčky / nýty na dřevěném rámu
        for nx, ny in (
            (rect.left + 2, rect.top + 2),
            (rect.right - 3, rect.top + 2),
            (rect.left + 2, rect.bottom - 3),
            (rect.right - 3, rect.bottom - 3),
        ):
            self.canvas.fill(config.COLOR_WOOD_SEAM if style == "wood" else config.COLOR_INK, (nx, ny, 2, 2))

        if snow_cap:
            self._draw_snow_cap(rect, thickness=3 if rect.height < 42 else 4)

    def _draw_button(
        self,
        key: str,
        rect: pygame.Rect,
        label: str,
        *,
        bg: tuple[int, int, int],
        fg: tuple[int, int, int] = config.COLOR_SNOW_BRIGHT,
        pressed: bool = False,
        winter_sign: bool = False,
    ) -> None:
        """Nakreslí retro pixel tlačítko na 480x270 canvas a uloží jeho logický hit-rect."""
        # Uložení klikací zóny v logických souřadnicích plátna (480x270)
        self.buttons[key] = rect.copy()

        draw_rect = rect.move(0, 1) if pressed else rect
        if not pressed:
            pygame.draw.rect(self.canvas, config.COLOR_INK, rect.move(2, 2))

        if winter_sign:
            # Dřevěný rámeček kolem tlačítka GO!
            pygame.draw.rect(self.canvas, config.COLOR_WOOD_MID, draw_rect)
            pygame.draw.rect(self.canvas, config.COLOR_INK, draw_rect, 1)
            face = draw_rect.inflate(-4, -4)
        else:
            face = draw_rect

        pygame.draw.rect(self.canvas, bg, face)
        # Bevel: světlý horní lem, tmavý dolní lem
        pygame.draw.line(self.canvas, _shade_color(bg, 1.25), face.topleft, (face.right - 1, face.top), 1)
        pygame.draw.line(self.canvas, _shade_color(bg, 0.70), (face.left, face.bottom - 1), (face.right - 1, face.bottom - 1), 1)
        pygame.draw.rect(self.canvas, config.COLOR_INK, face, 1)

        if winter_sign:
            self._draw_snow_cap(draw_rect, thickness=2)

        text_y = draw_rect.centery + (1 if winter_sign else 0)
        self._draw_text(self.font_sub, label, (draw_rect.centerx, text_y), fg, align="center", shadow=True)

    def _power_gradient_color(self, t: float) -> tuple[int, int, int]:
        """Plynulý barevný přechod power baru: zelená -> žlutá -> červená."""
        k = max(0.0, min(1.0, t))
        if k < 0.5:
            return _lerp_color(config.COLOR_POWER_GREEN, config.COLOR_POWER_YELLOW, k * 2.0)
        return _lerp_color(config.COLOR_POWER_YELLOW, config.COLOR_POWER_RED, (k - 0.5) * 2.0)

    def _draw_power_bar(self, rect: pygame.Rect, game: TobogganGame) -> None:
        """Výrazný power bar se šikmými pruhy, přechodem Z->Ž->Č a pulzujícím okrajem."""
        power = max(0.0, min(1.0, game.power))
        is_charging = game.phase == JumpPhase.CHARGING
        near_full = power >= 0.85

        # Pulzující vnější okraj při plném / téměř plném nabití
        if near_full and is_charging:
            pulse = 0.5 + 0.5 * math.sin(game.elapsed_time * 24.0)
            glow_col = _lerp_color(config.COLOR_FESTIVE_RED, config.COLOR_FLAME_INNER, pulse)
            pygame.draw.rect(self.canvas, glow_col, rect.inflate(4, 4), 2)
        elif near_full:
            pygame.draw.rect(self.canvas, config.COLOR_FESTIVE_GOLD, rect.inflate(2, 2), 1)

        # Výrazný kovovo-dřevěný rámeček baru
        pygame.draw.rect(self.canvas, config.COLOR_INK, rect.inflate(2, 2))
        pygame.draw.rect(self.canvas, (38, 48, 72), rect)

        # Prázdná drážka s jemnými dílky
        for seg in range(1, 10):
            gx = rect.left + int(rect.width * seg / 10)
            pygame.draw.line(self.canvas, (54, 68, 96), (gx, rect.top + 1), (gx, rect.bottom - 2), 1)

        # Výplň: plynulý gradient zelená -> žlutá -> červená + šikmé candy-cane / hazard pruhy
        fill_w = int(round(rect.width * power))
        if fill_w > 0:
            stripe_period = 10
            scroll = int(game.elapsed_time * 28.0) if is_charging else 0
            for dx in range(fill_w):
                grad_t = dx / max(1, rect.width - 1)
                base_col = self._power_gradient_color(grad_t)
                bright_col = _lerp_color(base_col, config.COLOR_SNOW_BRIGHT, 0.38)
                dark_col = _shade_color(base_col, 0.72)
                px = rect.left + dx
                for dy in range(rect.height):
                    # Šikmý pruh pod úhlem 45°
                    band = ((dx + dy - scroll) % stripe_period)
                    if band < 4:
                        col = bright_col
                    elif band < 8:
                        col = base_col
                    else:
                        col = dark_col
                    # Horní lesklý pixelový pruh
                    if dy == 1:
                        col = _lerp_color(col, config.COLOR_SNOW_BRIGHT, 0.35)
                    self.canvas.set_at((px, rect.top + dy), col)

        # Ryska předchozího pokusu (férová vizuální zpětná vazba)
        if game.last_try_power is not None:
            mx = rect.left + int(round(rect.width * game.last_try_power))
            marker_col = (
                config.COLOR_SKY_MID
                if game.last_try_outcome == JumpOutcome.SHORT
                else config.COLOR_FESTIVE_RED
            )
            pygame.draw.line(self.canvas, config.COLOR_INK, (mx, rect.top - 2), (mx, rect.bottom + 2), 3)
            pygame.draw.line(self.canvas, marker_col, (mx, rect.top - 2), (mx, rect.bottom + 2), 1)
            # Malý ukazatel nad ryskou
            pygame.draw.polygon(
                self.canvas,
                marker_col,
                [(mx - 2, rect.top - 3), (mx + 2, rect.top - 3), (mx, rect.top - 1)],
            )

        # Ostrý vnitřní a vnější obrys rámečku
        border_col = config.COLOR_FLAME_INNER if (near_full and is_charging) else config.COLOR_SNOW_BRIGHT
        pygame.draw.rect(self.canvas, border_col, rect, 1)

    def _render_play_hud(self, game: TobogganGame) -> None:
        """Horní zimní lišta (Level / Try / Score) + dolní Power Bar a zimní cedule GO!."""
        level = game.current_level

        # Horní informační cedule (modrá zimní cedule se sněhovou čepicí)
        top_rect = pygame.Rect(7, 5, config.PIXEL_WIDTH - 14, 31)
        self._draw_winter_sign(top_rect, style="blue", accent=config.COLOR_SKY_MID, snow_cap=True)

        level_tag = f"{level.code}: {level.title}"
        tag_color = config.COLOR_FESTIVE_GOLD if level.is_bonus else config.COLOR_SNOW_BRIGHT
        self._draw_text(self.font_sub, level_tag, (14, 11), tag_color)
        self._draw_text(self.font_small, level.intro_text, (14, 24), config.COLOR_SKY_BOTTOM)

        stats_text = f"{level.code} | Try:{game.tries_in_level} | Score:{game.score}"
        self._draw_text(
            self.font_sub,
            stats_text,
            (top_rect.right - 8, 14),
            config.COLOR_FESTIVE_GOLD,
            align="topright",
        )

        # Dolní ovládací panel: dřevěná zimní cedule s Power Barem a tlačítkem GO!
        deck = pygame.Rect(7, config.PIXEL_HEIGHT - 40, 268, 35)
        self._draw_winter_sign(deck, style="wood", snow_cap=True)

        self._draw_text(
            self.font_small,
            "POWER (DRŽ MEZERNÍK / GO)",
            (deck.left + 8, deck.top + 8),
            config.COLOR_SNOW_BRIGHT,
        )

        bar_rect = pygame.Rect(deck.left + 8, deck.top + 19, 190, 10)
        self._draw_power_bar(bar_rect, game)

        # Tlačítko GO! orámované jako zimní cedule se sněhovou čepicí
        go_rect = pygame.Rect(bar_rect.right + 8, deck.top + 10, 54, 20)
        is_charging = game.phase == JumpPhase.CHARGING
        self._draw_button(
            "go",
            go_rect,
            "GO!",
            bg=config.COLOR_FESTIVE_RED if is_charging else config.COLOR_FESTIVE_GREEN,
            pressed=is_charging,
            winter_sign=True,
        )

    def _draw_backdrop_veil(self, alpha: int = 92) -> None:
        veil = pygame.Surface((config.PIXEL_WIDTH, config.PIXEL_HEIGHT), pygame.SRCALPHA)
        veil.fill((22, 30, 52, alpha))
        self.canvas.blit(veil, (0, 0))

    def _render_title_overlay(self, game: TobogganGame) -> None:
        """Titulní obrazovka jako zimní dřevěná cedule s animovanou ukázkou saní."""
        self._draw_backdrop_veil(75)

        card = pygame.Rect(102, 22, 276, 218)
        self._draw_winter_sign(card, style="wood", accent=config.COLOR_FESTIVE_GOLD, snow_cap=True)

        bob = int(round(math.sin(game.elapsed_time * 3.0) * 2.0))
        cx = card.centerx
        self._draw_text(
            self.font_title,
            "TOBOGGAN JUMP",
            (cx, card.top + 24 + bob),
            config.COLOR_FESTIVE_GOLD,
            align="center",
        )
        self._draw_text(
            self.font_small,
            "Winter Remake (pocta Wedü Design, 2002)",
            (cx, card.top + 44),
            config.COLOR_SKY_BOTTOM,
            align="center",
        )

        # Živá animovaná ukázka saní s vlajícími šálami a kočkou
        preview = self._build_sled_sprite(speed=115.0, t=game.elapsed_time, with_crew=True)
        scaled_preview = pygame.transform.scale(preview, (preview.get_width() * 2, preview.get_height() * 2))
        self.canvas.blit(scaled_preview, scaled_preview.get_rect(center=(cx, card.top + 88)))

        # Tlačítka Start / O hře / Konec
        self._draw_button("start", pygame.Rect(cx - 64, card.top + 128, 128, 24), "Start", bg=config.COLOR_FESTIVE_GREEN, winter_sign=True)
        self._draw_button("about", pygame.Rect(cx - 64, card.top + 157, 128, 22), "O hře", bg=config.COLOR_FESTIVE_BLUE)
        self._draw_button("quit", pygame.Rect(cx - 64, card.top + 184, 128, 22), "Konec", bg=config.COLOR_FESTIVE_RED)

    def _render_about_overlay(self) -> None:
        """Informační obrazovka O hře ve stylu zimní cedule."""
        self._draw_backdrop_veil(105)
        card = pygame.Rect(46, 22, 388, 216)
        self._draw_winter_sign(card, style="wood", accent=config.COLOR_SKY_MID, snow_cap=True)

        self._draw_text(
            self.font_heading,
            "O hře — Toboggan Jump",
            (card.centerx, card.top + 22),
            config.COLOR_FESTIVE_GOLD,
            align="center",
        )

        lines = [
            "Veselý zimní remake klasické flashové hry Toboggan Jump (2002).",
            "",
            "Ovládání:",
            " • DRŽ MEZERNÍK nebo tlačítko GO — plní se power bar.",
            " • PUSŤ — saně s posádkou a kočkou se rozjedou po můstku.",
            " • Proleť obručí! Málo síly = pád, moc síly = přelet.",
            " • F11 / Alt+Enter — celá obrazovka (okno lze libovolně roztáhnout).",
            "",
            "Pravidla:",
            " • 6 kol s rostoucí obtížností (od 3. kola hořící obruč) + BONUS.",
            " • Běží 100% offline s vrstvou pro background worker a ML.",
        ]
        y = card.top + 38
        for line in lines:
            col = config.COLOR_SNOW_BRIGHT if line.startswith(" ") else config.COLOR_FESTIVE_GOLD
            if not line.startswith(" ") and not line.endswith(":"):
                col = config.COLOR_SKY_BOTTOM
            if line:
                self._draw_text(self.font_body, line, (card.left + 16, y), col)
            y += 12

        self._draw_button(
            "back",
            pygame.Rect(card.centerx - 58, card.bottom - 32, 116, 23),
            "Zpět do menu",
            bg=config.COLOR_FESTIVE_GREEN,
            winter_sign=True,
        )

    def _render_success_overlay(self, game: TobogganGame) -> None:
        """Dialog You Made It! orámovaný jako zimní cedule se sněhovou čepicí."""
        self._draw_backdrop_veil(84)
        card = pygame.Rect(108, 56, 264, 134)
        self._draw_winter_sign(card, style="wood", accent=config.COLOR_FESTIVE_GREEN, snow_cap=True)

        self._draw_text(
            self.font_heading,
            "You Made It!",
            (card.centerx, card.top + 22),
            config.COLOR_POWER_GREEN,
            align="center",
        )
        self._draw_text(
            self.font_body,
            game.last_summary.feedback,
            (card.centerx, card.top + 44),
            config.COLOR_SNOW_BRIGHT,
            align="center",
        )

        level = game.current_level
        meta = f"{level.code} na pokus č. {game.tries_in_level}  |  +{game.last_summary.points_earned} b."
        self._draw_text(
            self.font_sub,
            meta,
            (card.centerx, card.top + 64),
            config.COLOR_FESTIVE_GOLD,
            align="center",
        )

        if game.last_summary.precision_bonus > 0:
            self._draw_text(
                self.font_small,
                f"Bonus za přesnost středu: +{game.last_summary.precision_bonus} b.",
                (card.centerx, card.top + 81),
                config.COLOR_SKY_BOTTOM,
                align="center",
            )

        btn_label = "Vánoční finále!" if game.level_index + 1 >= game.total_levels else "Další kolo (Space)"
        self._draw_button(
            "next",
            pygame.Rect(card.centerx - 68, card.bottom - 34, 136, 24),
            btn_label,
            bg=config.COLOR_FESTIVE_GREEN,
            winter_sign=True,
        )

    def _render_crash_overlay(self, game: TobogganGame) -> None:
        """Dialog You Crashed! orámovaný jako zimní cedule se sněhovou čepicí."""
        self._draw_backdrop_veil(88)
        card = pygame.Rect(108, 60, 264, 126)
        self._draw_winter_sign(card, style="wood", accent=config.COLOR_FESTIVE_RED, snow_cap=True)

        self._draw_text(
            self.font_heading,
            "You Crashed!",
            (card.centerx, card.top + 22),
            config.COLOR_FESTIVE_RED,
            align="center",
        )
        self._draw_text(
            self.font_body,
            game.last_summary.feedback,
            (card.centerx, card.top + 46),
            config.COLOR_SNOW_BRIGHT,
            align="center",
        )
        self._draw_text(
            self.font_small,
            f"{game.current_level.code} — Try {game.tries_in_level} (ryska ukazuje minulý pokus)",
            (card.centerx, card.top + 65),
            config.COLOR_SKY_BOTTOM,
            align="center",
        )

        self._draw_button(
            "retry",
            pygame.Rect(card.centerx - 64, card.bottom - 34, 128, 24),
            "Try Again (Space)",
            bg=config.COLOR_FESTIVE_RED,
            winter_sign=True,
        )

    def _render_win_overlay(self, game: TobogganGame) -> None:
        """Vítězná vánoční cedule po dokončení bonusového kola."""
        self._draw_backdrop_veil(84)
        card = pygame.Rect(88, 32, 304, 194)
        self._draw_winter_sign(card, style="wood", accent=config.COLOR_FESTIVE_GOLD, snow_cap=True)

        self._draw_text(
            self.font_title,
            "You Win!!!",
            (card.centerx, card.top + 26),
            config.COLOR_FESTIVE_GOLD,
            align="center",
        )
        self._draw_text(
            self.font_heading,
            "Happy Holidays",
            (card.centerx, card.top + 50),
            config.COLOR_POWER_GREEN,
            align="center",
        )

        preview = self._build_sled_sprite(speed=140.0, t=game.elapsed_time, with_crew=True)
        scaled = pygame.transform.scale(preview, (preview.get_width() * 2, preview.get_height() * 2))
        self.canvas.blit(scaled, scaled.get_rect(center=(card.centerx, card.top + 96)))

        self._draw_text(
            self.font_sub,
            f"Skóre: {game.score} bodů  |  Pokusů: {game.total_tries}",
            (card.centerx, card.top + 138),
            config.COLOR_SNOW_BRIGHT,
            align="center",
        )

        self._draw_button(
            "play_again",
            pygame.Rect(card.centerx - 114, card.bottom - 36, 104, 24),
            "Hrát znovu",
            bg=config.COLOR_FESTIVE_GREEN,
            winter_sign=True,
        )
        self._draw_button(
            "menu",
            pygame.Rect(card.centerx + 10, card.bottom - 36, 104, 24),
            "Hlavní menu",
            bg=config.COLOR_FESTIVE_BLUE,
            winter_sign=True,
        )

    def _render_worker_badge(self, status_text: str, running: bool) -> None:
        """Nenápadný retro stavový řádek background workeru v pravém dolním rohu."""
        text_surf = self.font_small.render(status_text, False, config.COLOR_SNOW_BRIGHT)
        badge_w = text_surf.get_width() + 15
        badge_h = 13
        badge_rect = pygame.Rect(
            config.PIXEL_WIDTH - badge_w - 7,
            config.PIXEL_HEIGHT - badge_h - 6,
            badge_w,
            badge_h,
        )
        pygame.draw.rect(self.canvas, config.COLOR_PANEL_BG_BLUE, badge_rect)
        pygame.draw.rect(self.canvas, config.COLOR_INK, badge_rect, 1)

        dot_col = config.COLOR_POWER_GREEN if running else config.COLOR_SNOW_SHADOW
        pygame.draw.circle(self.canvas, dot_col, (badge_rect.left + 5, badge_rect.centery), 2)
        self._draw_text(
            self.font_small,
            status_text,
            (badge_rect.left + 10, badge_rect.top + 2),
            config.COLOR_SNOW_BRIGHT,
            shadow=True,
        )

    def hit_test(self, pos: tuple[int, int]) -> str | None:
        """Vrátí klíč tlačítka pod kurzorem myši (v souřadnicích aktuálního okna)."""
        canvas_pos = self.screen_to_canvas(pos)
        if canvas_pos is None:
            return None
        for key, rect in self.buttons.items():
            if rect.collidepoint(canvas_pos):
                return key
        return None
