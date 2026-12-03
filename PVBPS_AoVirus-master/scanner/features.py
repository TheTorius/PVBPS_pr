"""Extrakce centrálních příznaků z jednoho souboru pro skener citlivých dat.

CO TO DĚLÁ
    Otevře jeden soubor, ověří, že je bezpečné ho číst (velikost, binární
    sniff, null-bajty), přečte vzorek, dekóduje ho a sestaví vektor příznaků
    pro ``ml.Predictor``. Vrací i vzorek textu, aby nad ním mohla běžet
    pravidla z ``scanner/rules.py`` bez druhého čtení disku.

CO SE NESMÍ ROZBIT
    - ``extract()`` nikdy nesmí vyhodit výjimku kvůli jednomu souboru:
      vrátí ``ExtractionResult`` s ``ok=False`` a důvodem, aby sken pokračoval.
    - Soubor se otevírá v binárním režimu, aby dekódování bylo pod kontrolou
      a nespadlo na ``UnicodeDecodeError`` uprostřed.

ZÁMĚRNÉ ROZHODNUTÍ: JEDNO ČTENÍ
    Čtení disku je nejdražší část skenu. Vzorek se proto přečte jednou, hned
    se ověří a uloží do výsledku pro pravidla i pro prediktor. Zvláštní čtení
    pro pravidla by sken zrychlilo jen na úkor dvojí práce se stejnými daty.

ZÁMĚRNÉ ROZHODNUTÍ: PROČ VLASTNÍ PŘÍZNAKY
    Model v ``ml/predictor.py`` počítá substituty sám, ale jen nad textem,
    který dostane. Tady se navíc dodávají příznaky z metadat souboru
    (přípona, jméno, cesta, velikost, stáří), které model z textu nikdy
    nevyčte, a proto by bez nich byl slepý.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Final, Mapping

from ml.predictor import Predictor

# ---------------------------------------------------------------------------
# Konstanty extrakce
# ---------------------------------------------------------------------------
# Kolik bajtů nejvýše přečíst do vzorku pro pravidla i pro model.
SAMPLE_BYTES: Final[int] = 96 * 1024

# Podíl nulových bajtů, po jehož překročení se soubor považuje za binární.
BINARY_NULL_RATIO: Final[float] = 0.02

# Mezní hodnoty pro příznaky velikosti v bajtech; nad ``HUGE`` se soubor i
# přeskakuje (proto není „kolik bajtů přečíst navíc“).
SIZE_SMALL_MAX: Final[int] = 16 * 1024
SIZE_MEDIUM_MAX: Final[int] = 256 * 1024
SIZE_LARGE_MAX: Final[int] = 2 * 1024 * 1024
SIZE_HUGE_MAX: Final[int] = 8 * 1024 * 1024

# Povolené přípony: co vůbec nemá smysl otevírat (binárky, archivy, média).
DENY_SUFFIXES: Final[frozenset[str]] = frozenset((
    "exe", "dll", "so", "dylib", "pyc", "pyo", "pyd", "o", "obj", "lib", "a",
    "zip", "tar", "gz", "tgz", "bz2", "xz", "7z", "rar", "cab", "iso", "img",
    "jpg", "jpeg", "png", "gif", "bmp", "ico", "webp", "tif", "tiff", "heic",
    "mp3", "mp4", "m4a", "wav", "flac", "ogg", "avi", "mkv", "mov", "webm",
    "ttf", "otf", "woff", "woff2", "eot", "class", "jar", "war", "db", "sqlite",
    "mdb", "mpg", "mpeg", "3gp", "psd", "ai", "eps", "swf",
))

# Soubory bez přípony, které seberou kvůli jménu (klíče, přihlašovadla nástrojů).
SSH_KEY_NAMES: Final[frozenset[str]] = frozenset((
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", ".netrc", ".npmrc",
    ".pgpass", ".git-credentials", "known_hosts",
))

# Klíčová slova, podle kterých se pozná „konfigurace“, i když má jinou příponu.
KEYWORD_TRY: Final[tuple[str, ...]] = ("config", "secret", "token", "key", "credential",
                                       "password", "heslo", ".env", ".bak")

# Adresáře, kde se citlivé soubory typicky vyskytují i bez shody v příponě.
SUSPICIOUS_PATHS: Final[tuple[str, ...]] = (".ssh", ".aws", ".gnupg", ".config", ".docker",
                                           ".kube", "appdata/local")

# Meze v dnech pro příznaky čerstvosti souboru (7 dní, 90 dní, 1 rok).
RECENCY_BUCKETS: Final[tuple[float, float, float]] = (7.0, 90.0, 365.0)

# Kolik bajtů hlavičky se vezme pro binární sniff (menší než snímací vzorek).
SNIFF_BYTES: Final[int] = 4096

# Kolik bajtů nejvýše druhé fáze čte po snadném vytažení interpretačních hlaviček.
MIN_SAMPLE_BYTES: Final[int] = 1024


@dataclass(slots=True)
class ExtractionResult:
    """Výsledek extrakce z jednoho souboru.

    ``ok=True`` znamená, že soubor prošel kontrolami a příznaky jsou použitelné.
    ``ok=False`` nese v ``reason`` důvod vynechání (velký soubor, binárka, práva).
    """

    path: Path
    ok: bool
    reason: str = ""
    features: dict[str, float] = field(default_factory=dict)
    text: str = ""  # dekódovaný vzorek pro pravidla (nikdy celý soubor)
    size: int = 0
    modified: float = 0.0  # st_mtime v sekundách epochy, pro příznak čerstvosti


def _suffix_of(path: Path) -> str:
    """Vrátí příponu bez tečky (lowercase), nebo prázdný řetězec."""
    # ``.env`` je pro pathlib něco jiného než přípona, proto vlastní ošetření.
    name = path.name.lower()
    if name.startswith(".") and name.count(".") == 1:
        return name.lstrip(".")
    # Ostatní: bere se pravá přípona, tečka se odřízne
    return path.suffix.lower().lstrip(".")


def _sniff_binary(chunk: bytes) -> bool:
    """Rozhodne, zda prvních ``chunk`` bajtů vypadá jako binární obsah."""
    # Prázdný soubor není binárka, jen prázdný.
    if not chunk:
        return False
    # Nulové bajty jsou jasná známka binárky (null pad se v textu prakticky nevyskytuje).
    if chunk.count(b"\x00") / len(chunk) > BINARY_NULL_RATIO:
        return True
    # Hodně „neviditelných“ bajtů (mimo tab/nový řádek) přes mez také znamená binárku.
    control = sum(1 for b in chunk if b < 32 and b not in (9, 10, 13))
    return control / len(chunk) > BINARY_NULL_RATIO


def _decode(raw: bytes) -> str:
    """Dekóduje bajty s ústupovou řadou kódování a nikdy nevyhodí výjimku."""
    # UTF-8 s náhradou rozbitých znaků; čeština a většina evropských textů tím projde.
    for encoding in ("utf-8", "utf-16", "cp1250", "latin-1"):
        try:
            return raw.decode(encoding, errors="replace")
        except LookupError:  # kódování není v této platformě k dispozici
            continue
    # Poslední záchrana: bez dekódování aspoň ASCII část.
    return raw.decode("ascii", errors="replace")


class Extractor:
    """Sestavuje vektor příznaků pro ``ml.Predictor`` a vzorek pro pravidla."""

    def __init__(
        self,
        predictor: Predictor,
        include_suffixes: tuple[str, ...],
        max_bytes: int,
        sniff_bytes: int = SNIFF_BYTES,
    ) -> None:
        # Prediktor se drží kvůli jeho tabulkám přípon a jmen
        self.predictor = predictor
        # Normalizované přípony bez tečky
        self._include = frozenset(s.lower().lstrip(".") for s in include_suffixes)
        # Práh velikosti a sniff drží nad config
        self._max_bytes = max(1024, int(max_bytes))
        self._sniff_bytes = max(16, int(sniff_bytes))

    # ------------------------------------------------------------------
    # Veřejná kontrola zajímavosti
    # ------------------------------------------------------------------
    def is_candidate(self, path: Path) -> tuple[bool, str]:
        """Rozhodne, zda soubor vůbec stojí za čtení.

        Returns:
            Dvojice ``(zajímavý, důvod_vynechání)``. Důvod je prázdný při ``True``.
        """
        # Deny list = binárky, archivy, média
        if _suffix_of(path) in DENY_SUFFIXES:
            return False, "deny-suffix"
        # Přípona v include listu = bereme
        if _suffix_of(path) in self._include:
            return True, ""
        # Bez známé přípony rozhoduje jméno (id_rsa, .netrc, .env.local…)
        low_name = path.name.lower()
        if low_name in SSH_KEY_NAMES or any(k in low_name for k in KEYWORD_TRY):
            return True, ""
        # A nakonec podezřelé cestě, i bez shody
        low_path = str(path).lower()
        if any(seg in low_path for seg in SUSPICIOUS_PATHS):
            return True, ""
        return False, "extension-not-included"

    # ------------------------------------------------------------------
    # Extrakce
    # ------------------------------------------------------------------
    def extract(self, path: Path) -> ExtractionResult:
        """Přečte soubor a sestaví příznaky. Nikdy nevyhodí výjimku z chyb souboru."""
        # stat slouží k velikosti i k příznaku čerstvosti
        try:
            stat = path.stat()
        except OSError as exc:
            return ExtractionResult(path=path, ok=False, reason=f"stat: {exc.strerror}")

        # Kontroly před čtením: jen regulérní neprázdný soubor v limitu
        if not path.is_file():
            return ExtractionResult(path=path, ok=False, reason="not-a-file")
        if stat.st_size == 0:
            return ExtractionResult(path=path, ok=False, reason="empty")
        if stat.st_size > SIZE_HUGE_MAX:
            return ExtractionResult(path=path, ok=False, reason="huge")
        if stat.st_size > self._max_bytes:
            return ExtractionResult(path=path, ok=False, reason="too-large")

        # Čtení: nejprve sniff hlavičky, pak jeden vzorek na zbytek limitu
        try:
            with path.open("rb") as handle:
                sniff = handle.read(min(self._sniff_bytes, self._max_bytes))
                if _sniff_binary(sniff):
                    return ExtractionResult(path=path, ok=False, reason="binary")
                # Zbytek už stačí do limitu, další kvůli jednomu souboru nepřetáčíme
                rest = handle.read(max(0, self._max_bytes - len(sniff)))
        except OSError as exc:
            return ExtractionResult(path=path, ok=False, reason=f"read: {exc.strerror}")

        text = _decode(sniff + rest)
        features = self._features(path, stat.st_size, stat.st_mtime, text)
        return ExtractionResult(
            path=path, ok=True, features=features, text=text,
            size=stat.st_size, modified=stat.st_mtime,
        )
    # ------------------------------------------------------------------
    # Příznaky
    # ------------------------------------------------------------------
    def _features(self, path: Path, size: int, modified: float, text: str) -> dict[str, float]:
        """Sestaví metadata příznaky a přidá substituce modelu.

        Args:
            path: Zkoumaný soubor.
            size: Velikost v bajtech.
            modified: ``st_mtime`` v sekundách epochy.
            text: Dekódovaný vzorek.

        Returns:
            Slovník příznaků pro ``Predictor.predict``.
        """
        # Metadata: relativní cesta, jméno a přípona se normalizují pro tabulky modelu.
        relative = str(path).replace(os.sep, "/")
        suffix = _suffix_of(path)
        name = path.name

        # Prediktor má vlastní výpočet substitutů, tady se jen vyvolá.
        features = dict(self.predictor.features_from_text(
            text, filename=name, suffix=suffix, relative_path=relative,
        ))

        # Velikost se třídí do bucketů; velký soubor má nižší hustotu tajností.
        features["size_bucket_small"] = 1.0 if size <= SIZE_SMALL_MAX else 0.0
        features["size_bucket_medium"] = 1.0 if SIZE_SMALL_MAX < size <= SIZE_MEDIUM_MAX else 0.0
        features["size_bucket_large"] = 1.0 if SIZE_MEDIUM_MAX < size <= SIZE_LARGE_MAX else 0.0
        features["size_bucket_huge"] = 1.0 if size > SIZE_LARGE_MAX else 0.0

        # Stáří: novější soubory jsou pravděpodobně aktuální, ne archivní
        age_days = max(0.0, (datetime.now(timezone.utc).timestamp() - modified) / 86_400.0)
        features["recent_7d"] = 1.0 if age_days <= RECENCY_BUCKETS[0] else 0.0
        features["recent_90d"] = 1.0 if age_days <= RECENCY_BUCKETS[1] else 0.0
        features["stale_1y"] = 1.0 if age_days > RECENCY_BUCKETS[2] else 0.0

        # Soubor je čitelný text (binárka by skončila dřív), ta sebevědomě řídí model.
        features["text_ratio"] = 1.0
        return features