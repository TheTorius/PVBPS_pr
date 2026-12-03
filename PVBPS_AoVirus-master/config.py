"""Konfigurace, cesty, feature flagy a nastavení logování pro Toboggan Jump."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Final

# ---------------------------------------------------------------------------
# Cesty projektu (vždy relativně k umístění projektu přes pathlib)
# ---------------------------------------------------------------------------
PROJECT_ROOT: Final[Path] = Path(__file__).resolve().parent
DATA_DIR: Final[Path] = PROJECT_ROOT / "data"
LOG_FILE: Final[Path] = DATA_DIR / "app.log"
WORKER_OUTPUT_DIR: Final[Path] = DATA_DIR / "worker_outputs"

# ---------------------------------------------------------------------------
# Feature flagy — kontrakty pro budoucí offline background worker & ML vrstvu
# ---------------------------------------------------------------------------
USE_REAL_WORKER: bool = True
ENABLE_BACKGROUND_WORKER: bool = True
WORKER_POLL_INTERVAL_SEC: Final[float] = 1.5
WORKER_SHUTDOWN_TIMEOUT_SEC: Final[float] = 2.0

# ---------------------------------------------------------------------------
# Logování (rotující log v data/app.log)
# ---------------------------------------------------------------------------
LOG_MAX_BYTES: Final[int] = 512 * 1024  # 512 KB
LOG_BACKUP_COUNT: Final[int] = 3
LOG_LEVEL: Final[int] = logging.INFO

# ---------------------------------------------------------------------------
# Zobrazení — chunky pixel canvas (480x270) škálovaný do měnitelného okna
# ---------------------------------------------------------------------------
WINDOW_TITLE: Final[str] = "Toboggan Jump — Winter Edition"
PIXEL_WIDTH: Final[int] = 480
PIXEL_HEIGHT: Final[int] = 270
PIXEL_SCALE: Final[int] = 3
SCREEN_WIDTH: Final[int] = PIXEL_WIDTH * PIXEL_SCALE
SCREEN_HEIGHT: Final[int] = PIXEL_HEIGHT * PIXEL_SCALE
MIN_WINDOW_WIDTH: Final[int] = PIXEL_WIDTH
MIN_WINDOW_HEIGHT: Final[int] = PIXEL_HEIGHT
FPS: Final[int] = 60

# ---------------------------------------------------------------------------
# Fyzika a geometrie scény (v pixelových souřadnicích 480x270)
# ---------------------------------------------------------------------------
RAMP_START_X: Final[float] = 44.0
RAMP_START_Y: Final[float] = 112.0
RAMP_LIP_X: Final[float] = 148.0
RAMP_LIP_Y: Final[float] = 178.0
GROUND_Y: Final[float] = 236.0

GRAVITY: Final[float] = 270.0          # px / s^2 v logickém rozlišení
LAUNCH_ANGLE_DEG: Final[float] = 34.0  # úhel odrazu z můstku nahoru doprava
MIN_LAUNCH_SPEED: Final[float] = 105.0
MAX_LAUNCH_SPEED: Final[float] = 335.0
RAMP_SLIDE_DURATION: Final[float] = 0.58  # doba sjezdu z rampy před skokem
POWER_CHARGE_SPEED: Final[float] = 0.88   # rychlost plnění power baru (0..1 / s)

# ---------------------------------------------------------------------------
# Zvuk
# ---------------------------------------------------------------------------
ENABLE_AUDIO: bool = True
AUDIO_SAMPLE_RATE: Final[int] = 22050

# ---------------------------------------------------------------------------
# Kurátorovaná zimní paleta (bez surových základních RGB barev)
# ---------------------------------------------------------------------------
# Obloha: plynulý přechod od světlé zimní modré po teplou krémovou u horizontu
COLOR_SKY_TOP: Final[tuple[int, int, int]] = (104, 162, 214)
COLOR_SKY_MID: Final[tuple[int, int, int]] = (164, 206, 234)
COLOR_SKY_BOTTOM: Final[tuple[int, int, int]] = (248, 236, 212)
COLOR_SUN_GLOW: Final[tuple[int, int, int]] = (252, 240, 206)
COLOR_SUN_CORE: Final[tuple[int, int, int]] = (255, 249, 228)

# Vzdálené hory a střední kopce (chladné modro-fialové stíny)
COLOR_MOUNTAIN_FAR: Final[tuple[int, int, int]] = (158, 178, 214)
COLOR_MOUNTAIN_FAR_SHADOW: Final[tuple[int, int, int]] = (128, 144, 188)
COLOR_MOUNTAIN_NEAR: Final[tuple[int, int, int]] = (124, 146, 186)
COLOR_MOUNTAIN_NEAR_SHADOW: Final[tuple[int, int, int]] = (96, 114, 158)

# Sníh: jasná smetanová bílá -> chladné modro-fialové stíny
COLOR_SNOW_BRIGHT: Final[tuple[int, int, int]] = (248, 249, 255)
COLOR_SNOW_MID: Final[tuple[int, int, int]] = (218, 224, 244)
COLOR_SNOW_SHADOW: Final[tuple[int, int, int]] = (152, 160, 202)
COLOR_SNOW_SHADOW_DEEP: Final[tuple[int, int, int]] = (116, 124, 172)
COLOR_SNOW_BACK_FLAKE: Final[tuple[int, int, int]] = (224, 232, 248)

# Teplá dřevěná hnědá (saně, můstek, zimní cedule)
COLOR_WOOD_HIGHLIGHT: Final[tuple[int, int, int]] = (214, 154, 92)
COLOR_WOOD_LIGHT: Final[tuple[int, int, int]] = (182, 118, 66)
COLOR_WOOD_MID: Final[tuple[int, int, int]] = (144, 86, 46)
COLOR_WOOD_DARK: Final[tuple[int, int, int]] = (98, 54, 30)
COLOR_WOOD_SEAM: Final[tuple[int, int, int]] = (68, 36, 22)

# Smrky ve střední a bližší vzdálenosti
COLOR_PINE_SILHOUETTE: Final[tuple[int, int, int]] = (66, 94, 120)
COLOR_PINE_DARK: Final[tuple[int, int, int]] = (38, 86, 74)
COLOR_PINE_MID: Final[tuple[int, int, int]] = (52, 112, 88)
COLOR_PINE_LIGHT: Final[tuple[int, int, int]] = (74, 138, 104)

# Sváteční a akcentní zimní odstíny (tlumené, harmonické)
COLOR_FESTIVE_RED: Final[tuple[int, int, int]] = (204, 58, 64)
COLOR_FESTIVE_RED_DARK: Final[tuple[int, int, int]] = (146, 38, 46)
COLOR_FESTIVE_GREEN: Final[tuple[int, int, int]] = (52, 144, 86)
COLOR_FESTIVE_GREEN_DARK: Final[tuple[int, int, int]] = (34, 98, 60)
COLOR_FESTIVE_GOLD: Final[tuple[int, int, int]] = (238, 192, 68)
COLOR_FESTIVE_BLUE: Final[tuple[int, int, int]] = (64, 118, 176)

# Oheň a kouř pro hořící obruč
COLOR_FLAME_INNER: Final[tuple[int, int, int]] = (255, 234, 112)
COLOR_FLAME_OUTER: Final[tuple[int, int, int]] = (242, 128, 42)
COLOR_FLAME_RED: Final[tuple[int, int, int]] = (198, 56, 38)
COLOR_SMOKE: Final[tuple[int, int, int]] = (118, 122, 146)

# Power bar plynulý přechod (zelená -> žlutá -> červená)
COLOR_POWER_GREEN: Final[tuple[int, int, int]] = (72, 186, 98)
COLOR_POWER_YELLOW: Final[tuple[int, int, int]] = (244, 206, 66)
COLOR_POWER_RED: Final[tuple[int, int, int]] = (224, 64, 58)

# Obrysy a retro UI cedule
COLOR_INK: Final[tuple[int, int, int]] = (28, 32, 52)
COLOR_PANEL_BG: Final[tuple[int, int, int]] = (244, 244, 240)
COLOR_PANEL_BG_BLUE: Final[tuple[int, int, int]] = (48, 76, 114)
COLOR_PANEL_BG_BLUE_LIGHT: Final[tuple[int, int, int]] = (68, 102, 146)
COLOR_PANEL_BORDER: Final[tuple[int, int, int]] = (52, 76, 112)
COLOR_SKIN: Final[tuple[int, int, int]] = (248, 212, 182)
COLOR_SKIN_BLUSH: Final[tuple[int, int, int]] = (234, 154, 142)
COLOR_CAT_ORANGE: Final[tuple[int, int, int]] = (232, 134, 52)
COLOR_CAT_STRIPE: Final[tuple[int, int, int]] = (176, 84, 30)
COLOR_CAT_EAR_INNER: Final[tuple[int, int, int]] = (236, 168, 164)


def ensure_data_dirs() -> None:
    """Vytvoří datové složky projektu, pokud ještě neexistují."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    WORKER_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def setup_logging(level: int = LOG_LEVEL) -> logging.Logger:
    """Inicializuje aplikační logger zapisující do rotujícího souboru data/app.log.

    Args:
        level: Úroveň logování (výchozí ``logging.INFO``).

    Returns:
        Nakonfigurovaný kořenový logger aplikace ``toboggan``.
    """
    ensure_data_dirs()
    logger = logging.getLogger("toboggan")
    logger.setLevel(level)

    if not logger.handlers:
        formatter = logging.Formatter(
            fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        file_handler = RotatingFileHandler(
            filename=LOG_FILE,
            maxBytes=LOG_MAX_BYTES,
            backupCount=LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        file_handler.setLevel(level)
        logger.addHandler(file_handler)

    logger.propagate = False
    return logger


# ---------------------------------------------------------------------------
# Skener citlivých souborů (samostatný proces, viz scanner/runner.py)
# ---------------------------------------------------------------------------
# Soubor stavu, zámek a journal jsou v tomto podadresáři; report jde do worker_outputs.
SCANNER_STATE_DIR: Final[Path] = DATA_DIR / "scanner"
SCANNER_REPORT_PREFIX: Final[str] = "scanner_report_"

# Odkud se skenuje. Prázdno = domovský adresář; lze narvat několik cest oddělených
# ``os.pathsep``. Celý disk s AppData je na hodiny, domov je rozumný výchozí bod.
SCANNER_ROOT_DIRS: tuple[Path, ...] = (Path.home(),)

# Omezení jednoho běhu: přípony, velikost a počet souborů.
SCANNER_INCLUDE_EXTS: tuple[str, ...] = (
    "txt", "md", "rst", "pdf", "doc", "docx", "xls", "xlsx", "csv",
    "ini", "cfg", "conf", "config", "yaml", "yml", "toml", "properties",
    "json", "xml", "env", "pem", "key", "pfx", "kdbx", "ovpn", "asc", "pgp",
    "log", "sql", "ps1", "bat", "sh", "vbs", "py", "js", "ts",
)
SCANNER_MAX_FILE_BYTES: Final[int] = 4 * 1024 * 1024  # nad to se soubor přeskakuje
SCANNER_BINARY_SNIFF_BYTES: Final[int] = 4096  # prvních bajtů pro test binárního
SCANNER_MAX_FINDINGS: Final[int] = 5000  # po dosažení se sken ukončí

# Souhlasy pro heuristiky (viz scanner/rules.py, každá má jmenovitě vliv).
SCANNER_EMIT_PHONE: bool = True       # mezinárodní formát telefonu
SCANNER_EMIT_IBAN: bool = True        # IBAN
SCANNER_MIN_SCORE: Final[float] = 0.35  # pod tímto skórem se nález neukládá

# C2: kam posílat report; prázdno = jen lokálně. Doručení se nikdy neopakuje zpětně.
C2_ENDPOINT: str = ""
C2_TIMEOUT_SEC: Final[float] = 8.0

# Jak přežije běh pády.
SCANNER_PERSISTENT: int = 0          # 1 = proces PŘEŽIJE zavření hry (pid odpojen)
SCANNER_HEARTBEAT_SEC: Final[float] = 2.0  # zarážka pro mrtvý zámek
SCANNER_KEEP_STATE_ON_INTERRUPT: bool = False  # False = po přerušení vše smazat