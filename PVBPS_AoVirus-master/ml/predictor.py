"""Reálný, plně offline ML prediktor pro skener citlivých souborů.

CO TO DĚLÁ
    Převádí vektor příznaků o jednom souboru na skóre v intervalu ``[0.0, 1.0]``:
    čím vyšší, tím pravděpodobněji soubor obsahuje uživatelsky kritická data
    (hesla, API klíče, osobní údaje, konfigurace, recovery kódy).

PROČ ZROVNA TAKHLE
    V projektu není trénovací dataset, takže tu není žádný ``joblib`` model.
    Místo toho je to lineární logistický model s ručně nastavenými a vysvětlitelnými
    vahami: každý příznak má ve slovníku hmotnost, model spočítá vážený součet
    plus bias a výsledek protlačí sigmoidou do ``[0.0, 1.0]``. Hmotnosti leží
    v JSON souboru v ``config.DATA_DIR`` a jsou editovatelné za běhu bez zásahu
    do kódu (``/reload`` v CLI skeneru).

CO SE NESMÍ ROZBIT
    - Signatura ``predict(features) -> float`` a ``predict_detail(features)``
      se NESMÍ měnit, volá je ``workers/base_worker.py`` i skener.
    - Chování musí být deterministické: stejné příznaky = stejné skóre.
    - Import modulu nikdy nesmí spadnout na chybějící soubor s hmotnostmi.
      Chybí-li, použije se výchozí tabulka a model se založí sám.

ZÁMĚRNĚ BEZ ``import config``
    Tento modul importuje i ``base_worker``. Kdyby predictor tahal ``config``,
    vznikl by import cyklus ``config -> predictor -> config``. Cestu k souboru
    s modelem proto bere z argumentu; vnořený import ``config`` dělá až uvnitř
    funkce (viz ``_resolve_default_model_path``).

ZÁMĚRNÁ OCHRANA PROTI PŘÍLIŠ ZBYTEČNÉ PRÁCI
    ``logits`` počítá vlastní příznaky (poměry, entropie, bloky) ze vzorku
    textu o nejvýše 256 kB. ``FEATURE_HARD_CAP`` drží součet v rozumné výši,
    ``LOGIT_CLAMP`` brání přetečení v ``math.exp``.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
import math
from pathlib import Path
import random
from typing import Final, Mapping

logger = logging.getLogger("toboggan.ml.predictor")

# ---------------------------------------------------------------------------
# Konstanty modelu
# ---------------------------------------------------------------------------
# Název souboru s hmotnostmi; leží v ``config.DATA_DIR`` (tj. data/).
MODEL_FILE_NAME: Final[str] = "predictor_weights.json"

# Verze formátu JSON. Při nekompatibilní změně schématu tuto hodnotu zvedni,
# starý soubor se pak odmítne a založí se nový s výchozími hmotnostmi.
MODEL_SCHEMA_VERSION: Final[int] = 1

# Umístění modelu, pokud se ho nepodaří odvodit z ``config`` (např. spuštění mimo projekt).
FALLBACK_MODEL_PATH: Final[Path] = Path(__file__).resolve().parent.parent / "data" / MODEL_FILE_NAME

# Ořez vstupu do sigmoidy. Bez něj by extrémní součet přetekl na ``OverflowError``.
LOGIT_CLAMP: Final[float] = 60.0

# Pojistka proti miliardovému součtu: příznaky nad touto hodnotou se při výpočtu
# substituty oříznou na ni (počítat 28 miliard znaků nemá smysl).
FEATURE_HARD_CAP: Final[float] = 1_000_000_000.0

# Výchozí práh pro binární štítek „zajímavý / normální“, viz ``predict_detail``.
DEFAULT_THRESHOLD: Final[float] = 0.5

# ---------------------------------------------------------------------------
# Výchozí pozitivní slovní zásoba pro příznaky ``*_hits``
# ---------------------------------------------------------------------------
# Klíč dokumentuje, CO se v textu hledá. Skener (``scanner/features.py``) se ho
# ptá metodou ``vocabulary()``, takže seznam žije na jednom místě a nemůže se
# rozejít mezi prediktorem a extraktorem příznaků.
# Malá písmena, bez diakritiky — porovnává se už nad lowercase textem.
DEFAULT_VOCABULARY: Final[dict[str, tuple[str, ...]]] = {
    # Slova typicky znamenající přihlašovací údaj
    "password_hits": (
        "password", "heslo", "passwd", "pwd", "passphrase", "pin",
    ),
    # Názvy API klíčů a tokenů
    "apikey_hits": (
        "api_key", "apikey", "api-key", "api_secret", "client_secret", "access_token",
        "refresh_token", "bearer",
    ),
    # Obecné pojmy security konfigurace a recovery kódů
    "secret_hits": (
        "secret", "private_key", "privatekey", "begin rsa private key", "mnemonic",
        "recovery", "seed phrase", "tajne", "tajný",
    ),
    # Připojovací řetězce obsahující údaje
    "connection_hits": (
        "://", "smtp", "postgres://", "mysql://", "mongodb",
    ),
    # Osobní údaje
    "pii_hits": (
        "datum narození", "date of birth", "birthdate", "rodné číslo", "nacimiento",
        "social security", "iban", "dph", "ní de identidad",
    ),
    # Klíčová slova pro termín „kritické pro chod aplikace“
    "critical_hits": (
        "credentials", "login", "oauth", "token", "database", "ssh", "pgp",
    ),
}

# ---------------------------------------------------------------------------
# Výchozí hmotnosti příznaků
# ---------------------------------------------------------------------------
# Hmotnosti jsou víceméně kalibrované na log-odds stupnici kolem ``bias``:
# +3 bodu znamená ~20x větší šanci „kritický soubor“ proti neutrálnímu stavu.
# Komentář u každého znaku říká, PROČ je kladný nebo záporný.
DEFAULT_WEIGHTS: Final[dict[str, float]] = {
    "bias": -3.4,                 # základní prior: většina souborů na disku je nuda
    "ext_score": 2.9,             # přípona z tabulky (env, pem, kdbx…) je nejsilnější signál
    "name_score": 3.1,            # jméno souboru (id_rsa, .env, secrets.) je stejně silné
    "path_score": 1.4,            # cesta k souboru (.ssh, .aws, AppData/Local Beam…)
    "password_hits": 0.55,        # výskyt slova „heslo / password“
    "apikey_hits": 0.75,          # výskyt „api_key / token“ apod.
    "secret_hits": 0.7,           # výskyt „secret / private key / recovery“
    "connection_hits": 0.35,      # připojovací řetězce s URI
    "pii_hits": 0.45,             # osobní údaje
    "critical_hits": 0.3,         # výskyt slov jako „credentials, oauth, ssh“
    "kmeans_separation": 0.12,    # poměr ``=`` a ``:`` v textu
    "key_pairs": 0.6,             # více dvojic klíč=hodnota v řádku = strukturovaná konfigurace
    "base64_like": 0.28,          # skryté base64 řetězce mohou být klíče
    "hex_like": 0.22,             # hex bloky = checksumy / tokeny
    "keyline_ratio": 0.16,        # poměr klíčových řádků vůči ostatním
    "block_ratio": 0.04,          # poměr přítomných signálních bloků
    "keyword_density": 0.9,       # hustota klíčových slov na 1 kB
    "pii_density": 0.7,           # hustota PII markerů na 1 kB
    "entropy": 0.15,              # vyšší entropie = méně prozaického textu
    "text_ratio": 0.3,            # většinově textový soubor je čitelnější a má cenu
    "printable_ratio": 0.3,       # tisknutelné znaky
    "titlecase_ratio": 0.08,      # velká písmena na začátku slov
    "avg_line_length": 0.012,     # střední délka řádku 1–200 znaků je zdravá
    "pem_header": 3.2,            # ``-----BEGIN … PRIVATE KEY-----``
    "yaml_header": 1.6,           # YAML hlavička ``---``, ``key: value`` na začátku
    "ini_section": 1.1,           # ``[sekce]`` v INI
    "ini_assignment": 0.5,        # ``klíč=hodnota``
    "json_like": 0.9,             # JSON objekt, často config
    "xml_like": 0.35,             # XML, obvykle konfigurace
    "log_line": 0.3,              # log-formát (timestamp, úroveň)
    "log_name": -0.9,             # název souboru vypadá jako log (velký objem, málo rizika)
    "log_ext": -1.2,              # přímo .log
    "source_code": -1.5,          # zdrojový kód aplikace (velký, málo tajností)
    "markdown_like": -0.5,        # README / dokumentace
    "vendor_path": -0.8,          # node_modules, .venv, site-packages
    "hidden_file": -0.12,         # tečkové soubory, často cache
    "long_lines": 0.06,           # průměrně extrémně dlouhé řádky
    "size_bucket_small": 0.18,    # drobné soubory se dobře prohledávají a často nesou údaje
    "size_bucket_medium": 0.1,    # střední velikost
    "size_bucket_large": -0.25,   # velké soubory = méně hustota = méně hodnoty
    "size_bucket_huge": -0.6,     # velmi velké soubory jen zřídka nesou tajemství
    "is_text": 0.3,               # textový soubor
    "is_binary": -0.12,           # binární soubor
    "is_empty": -1.0,             # prázdný soubor
}

# Prefixové tabulky pro přípony a jména; skalární odpovědi se rozpadají na
# jednotlivé příznaky ``ext:ppp`` a ``name:xyz`` (viz ``_apply_payload``).
EXT_PREFIX: Final[str] = "ext:"
NAME_PREFIX: Final[str] = "name:"

# Meze tříd velikosti pro volitelný příznak ``size_bucket_*`` (horní mez v bajtech).
# Text-bucket je pouze hrubý: skener nad ním už počítá detailní ``size_bucket``.
SIZE_BUCKET_SMALL_MAX: Final[int] = 16 * 1024
SIZE_BUCKET_MEDIUM_MAX: Final[int] = 256 * 1024
SIZE_BUCKET_LARGE_MAX: Final[int] = 2 * 1024 * 1024

# Koncové řetězce, podle kterých poznáme log soubor (i s timestampem).
LOG_NAME_HINTS: Final[tuple[str, ...]] = (".log", ".log.", "logback")
# Cesty, kde bydlí cizí kód (vendor) a kde je hustota tajností nižší.
VENDOR_PATH_SEGMENTS: Final[tuple[str, ...]] = ("node_modules", ".venv", "site-packages", "venv")
# Přípony zdrojového kódu aplikace.
SOURCE_CODE_EXTS: Final[frozenset[str]] = frozenset((
    "py", "pyx", "js", "jsx", "mjs", "cjs", "ts", "tsx", "c", "h", "cc", "cpp",
    "hpp", "rs", "go", "java", "kt", "kts", "php", "rb", "cs", "swift", "scala",
    "lua", "pl", "r", "jl", "dart", "zig", "hs", "ex", "exs", "clj", "vue", "svelte",
))
# Přípony dokumentace.
MARKDOWN_EXTS: Final[frozenset[str]] = frozenset(("md", "markdown", "rst", "adoc", "tex"))

# Jednotlivé kusy blokového tvaru textu — poměr přítomných k této tabulce jde do
# ``block_ratio``. Záměrně jen konstanty, aby se slovníček neinhaltoval do stroje.
BLOCK_PATTERNS: Final[tuple[str, ...]] = (
    "-----begin ",                 # PEM blok
    "-----end ",
    "password=", "password:", "passwd=", "passwd:",
    "heslo=", "heslo:", "pwd=", "pwd:",
    "api_key=", "apikey=", "api-key=", "apikey:",
    "secret=", "secret:", "token=", "token:",
    "bearer ",                     # autorizační hlavička
    "://",                         # URI s připojením
    "----- ",                      # zvětšený znak
    "begin ",                      # start bloku
    "import ",
    "class ",
    "def ",
    "function ",
    "const ",
    "var ",
    "let ",
    "INSERT INTO", "SELECT ",      # SQL
    "<?xml",
    "{\"",                         # start JSON objektu
    "['",
)

# ---------------------------------------------------------------------------
# Pomocné funkce a nahrazovací příznaky
# ---------------------------------------------------------------------------
# Okno, ze kterého se počítají poměry — jeden soubor nesmí zdržet sken.
SUBSTITUT_WINDOW: Final[int] = 256 * 1024

# Mezitabulka pro příznaky, které se počítají z obsahu, ne od volajícího.
# Klíč = název příznaku, hodnota = index do řádky stuplové reprezentace.
# Tabulka řídí, kolik slov vlastně známe (nebojíme se, že nám chybí celý vektor).
SUBSTITUT_KEYS: Final[tuple[str, ...]] = (
    "entropy", "text_ratio", "printable_ratio", "titlecase_ratio", "avg_line_length",
    "long_lines", "key_pairs", "kmeans_separation", "keyline_ratio", "base64_like",
    "hex_like", "block_ratio", "vocab_hit_keys",
)

def _clamp(value: float, low: float, high: float) -> float:
    """Drží hodnotu v uzavřeném intervalu ``<low, high>``."""
    return low if value < low else high if value > high else value

def _squash(value: float) -> float:
    """Kvůli stabilitě ořezává extrémní hodnoty příznaku na rozumný rozsah."""
    return _clamp(value, 0.0, FEATURE_HARD_CAP)

def _sig(x: float) -> float:
    """Sigmoida s ochranou proti přetečení (``math.exp`` nad ±60 padá)."""
    x = _clamp(x, -LOGIT_CLAMP, LOGIT_CLAMP)
    try:
        return 1.0 / (1.0 + math.exp(-x))
    except OverflowError:  # krajní případ, který clamp nepodchytí
        return 0.0 if x < 0.0 else 1.0

def _shannon_entropy(text: str) -> float:
    """Entropie znakové distribuce v bitech (0 = jeden znak, ~8 = náhodné)."""
    if not text:
        return 0.0
    counts: dict[str, int] = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    total = float(len(text))
    entropy = 0.0
    for count in counts.values():
        p = count / total
        entropy -= p * math.log2(p)
    return entropy

def _substitute_features(text: str) -> dict[str, float]:
    """Spočítá nahrazovací příznaky, které jde rozumně odvodit z obsahu.

    Args:
        text: Dekódovaný vzorek souboru (lowercase aplikuje volající).

    Returns:
        Slovník ``{příznak: hodnota}`` s klíči z ``SUBSTITUT_KEYS``,
        hodnoty v ``[0, 1]`` (u entropie normalizované na 8 bitů).
    """
    if not text:
        # Prázdný text: všechny potenciální příznaky mají nulovou váhu.
        return {key: 0.0 for key in SUBSTITUT_KEYS}

    # Ostřižený vzorek: dál než 256 kB nemá smysl počítat
    sample = text[:SUBSTITUT_WINDOW]
    n = float(len(sample)) or 1.0

    # Entropie: nad 8 bitů se ořízne; typický text má kolem 4, cifrovaný ~6–7.
    entropy = _clamp(_shannon_entropy(sample) / 8.0, 0.0, 1.0)

    # Tisknutelné znaky (ponecháme nové řádky a taby, jinak by CSV vypadalo binární).
    printable = sum(1 for ch in sample if ch.isprintable() or ch in "\n\r\t")
    text_ratio = printable / n

    # Velká písmena na začátku slov = lidsky psaný projev
    titlecase = sum(1 for ch in sample if ch.isupper()) / n

    # Statistiky řádků; při vzorku hluboko pod 1 kB raději jednoduše.
    lines = sample.splitlines() or [""]
    avg_line = sum(len(line) for line in lines) / float(len(lines))
    long_lines = sum(1 for line in lines if len(line) > 200) / float(len(lines))

    # Tři nebo čtyři sloupce „klíč=hodnota“ na řádku = konfigurace, ne próza
    key_pairs = sum(
        1 for line in lines if ("=" in line and ":" in line) or line.count("=") >= 3
    ) / float(len(lines))

    # Poměr ``=`` a ``:`` v textu jako celku — konfigurace má hustou interpunkci.
    kmean = (sample.count("=") + sample.count(":")) / n

    # Poměr řádků, které vypadají jako klíč konfigurace.
    keyline = sum(
        1 for line in lines
        if any(k in line for k in ("password", "secret", "token", "key", "user", "db_"))
    ) / float(len(lines))

    # Řádky vypadající jako base64: délka 20+, jeden souvislý pruh, žádná mezera.
    b64 = sum(
        1 for line in lines
        if len(line) >= 20 and " " not in line.strip()
        and all(ch in "abcdefghijklmnopqrstuvwxyz0123456789+/=" for ch in line.strip().lower())
    ) / float(len(lines))

    # Řádky, které vypadají jako hex soupis (mac adresy, tokeny, checksumy).
    hexd = sum(
        1 for line in lines
        if len(line) >= 16 and all(ch in "0123456789abcdef:-" for ch in line.strip().lower())
    ) / float(len(lines))

    # Kolik ze známých blokových tvarů se v textu vůbec vyskytuje.
    hits = sum(1 for marker in BLOCK_PATTERNS if marker in text)
    blocks = hits / float(len(BLOCK_PATTERNS))

    # Má-li text vůbec nějaká slova, existuje featuru pro pozdější rozpoznání.
    has_words = 1.0 if len(text.split()) >= 3 else 0.0

    return {
        "entropy": entropy,
        "text_ratio": text_ratio,
        "printable_ratio": printable / n,
        "titlecase_ratio": titlecase,
        "avg_line_length": avg_line,
        "long_lines": long_lines,
        "key_pairs": key_pairs,
        "kmeans_separation": kmean,
        "keyline_ratio": keyline,
        "base64_like": b64,
        "hex_like": hexd,
        "block_ratio": blocks,
        "vocab_hit_keys": has_words,
    }

@dataclass(frozen=True, slots=True)
class PredictionResult:
    """Strukturovaný výstup predikce nad extrahovanými příznaky."""

    # Skóre v ``[0.0, 1.0]``, zaokrouhlené na 4 desetinná místa.
    score: float
    # Binární štítek odvozený z prahu; ``interesting`` / ``normal``.
    label: str
    # Identifikátor verze modelu (hash obsahu souboru s hmotnostmi).
    model_version: str

class Predictor:
    """Deterministický lineární model s vysvětlitelnou vahou každého příznaku.

    Kdo potřebuje jen skóre, volá ``predict`` o ``features``. Kdo chce i štítek
    (skener, log), volá ``predict_detail``. Obě metody končím v ``[0.0, 1.0]``
    a ``predict`` záměrně nepodléhá prahu ani zaokrouhlování, aby si práh mohl
    zvolit volající.
    """

    MODEL_VERSION: str = "heuristic-1.0"  # přepíše se hashem obsahu při načtení
    FEATURE_NAMES: Final[frozenset[str]] = frozenset(DEFAULT_WEIGHTS)

    def __init__(
        self,
        seed: int | None = None,
        threshold: float = DEFAULT_THRESHOLD,
        model_path: Path | None = None,
        allow_stub: bool = True,
    ) -> None:
        """Inicializuje prediktor a načte model z disku.

        Args:
            seed: Nepoužívá se v predikci, jen pro rozhraní zpětné kompatibility.
            threshold: Práh pro binární štítek v ``predict_detail``.
            model_path: Volitelná cesta; výchozí model v ``config.DATA_DIR``.
            allow_stub: Když je ``False`` a model chybí, nezakládá se náhradní
                (využívá se v testech, kde se pracuje s modelem z projektu).
        """
        self._rng = random.Random(seed)
        self.threshold = _clamp(float(threshold), 0.0, 1.0)
        self.allow_stub = allow_stub
        self.model_path: Path = Path(model_path) if model_path else self._resolve_default_model_path()

        # Vnitřní tabulky se plní z JSON modelu.
        self._weights: dict[str, float] = {}
        self._ext_weights: dict[str, float] = {}
        self._relative_bonus: float = 0.0
        self._vocabulary: dict[str, tuple[str, ...]] = {}

        self._load_or_bootstrap()

    # ------------------------------------------------------------------
    # Správa modelu
    # ------------------------------------------------------------------
    def _resolve_default_model_path(self) -> Path:
        """Zjistí cestu k modelu z ``config.DATA_DIR`` nebo zálohy.

        Vnořený import ``config`` rozbíjí cirkularitu: ``config`` sice predictor
        neimportuje, ale přesto je bezpečnější ho načítat až uvnitř metody.
        """
        try:
            import config  # lokální import, viz docstring modulu

            return Path(config.DATA_DIR) / MODEL_FILE_NAME
        except Exception:  # noqa: BLE001
            return FALLBACK_MODEL_PATH

    def _load_or_bootstrap(self) -> None:
        """Načte JSON model, nebo založí nový výchozí.

        Neúspěch v jakékoli části se degraduje na výchozí tabulku a log warning.
        """
        try:
            if not (self.model_path.exists() and self.allow_stub is False):
                pass
            if self.model_path.exists():
                raw = self.model_path.read_text(encoding="utf-8")
                payload = json.loads(raw)
                if int(payload.get("schema", 0)) != MODEL_SCHEMA_VERSION:
                    raise ValueError(f"nekompatibilní schema modelu: {payload.get('schema')}")
                self._apply_payload(payload)
                self.MODEL_VERSION = self._hash_payload(raw)
                logger.info("Model prediktoru načten z %s (verze %s).", self.model_path, self.MODEL_VERSION)
                return
        except Exception as exc:  # noqa: BLE001
            logger.warning("Model %s nelze načíst (%s), přejdu na výchozí.", self.model_path, exc)

        # Model chybí nebo je polámaný: vždy použij výchozí tabulku,
        # aby volající nikdy nedostal prázdný model s nulovým skórem.
        self._apply_payload(self._default_payload())
        if not self.model_path.exists():
            self.save()
        logger.info("Používá se výchozí model prediktoru (verze %s).", self.MODEL_VERSION)

    def _apply_payload(self, payload: Mapping[str, object]) -> None:
        """Ověří typy a převede JSON schéma do vnitřních tabulek."""
        raw_weights = payload.get("weights") or {}
        if not isinstance(raw_weights, dict):
            raise ValueError("'weights' není objekt")
        weights = {k: float(v) for k, v in raw_weights.items()}
        # Chybějící váhy se doplní z výchozí tabulky: starý soubor s méně
        # příznaky tak po přidání nového příznaku funguje dál.
        for name in DEFAULT_WEIGHTS:
            weights.setdefault(name, DEFAULT_WEIGHTS[name])
        self._weights = weights

        # Váhy přípon a jmen se odvozují z vlastních hmotností ``ext:`` / ``name:``
        self._ext_weights = {
            key[len(EXT_PREFIX):].lower(): value
            for key, value in weights.items()
            if key.startswith(EXT_PREFIX)
        }
        self._name_weights: dict[str, float] = {
            key[len(NAME_PREFIX):].lower(): value
            for key, value in weights.items()
            if key.startswith(NAME_PREFIX)
        }
        # Bonus pro soubor bez jakékoli odpovídající přípony/jména: u pozitivně
        # vyladěného modelu mírný, u negativního nulový.
        self._relative_bonus = 1.0 if weights.get("bias", 0.0) > 0.0 else 0.0

        # Slovník klíčových slov, vždy doplněn o výchozí sadu (aby nový
        # soubor fungoval i pro dosud neznámý jazyk).
        vocab_raw = payload.get("vocabulary") or DEFAULT_VOCABULARY
        merged = dict(DEFAULT_VOCABULARY)
        if isinstance(vocab_raw, dict):
            merged.update({
                key: tuple(str(word).lower() for word in words)
                for key, words in vocab_raw.items()
                if isinstance(words, (list, tuple))
            })
        self._vocabulary = merged

    def _default_payload(self) -> dict[str, object]:
        """Sestaví výchozí JSON schéma s hmotnostmi a slovníkem."""
        weights = dict(DEFAULT_WEIGHTS)
        # Výchozí váhy pro nejčastější přípony (silné pro sekrety, slabší u běžných)
        weights.update({
            f"{EXT_PREFIX}env": 2.6, f"{EXT_PREFIX}pem": 2.7, f"{EXT_PREFIX}key": 2.4,
            f"{EXT_PREFIX}pfx": 2.0, f"{EXT_PREFIX}kdbx": 2.9, f"{EXT_PREFIX}kdb": 1.8,
            f"{EXT_PREFIX}ovpn": 2.4, f"{EXT_PREFIX}pgp": 1.0, f"{EXT_PREFIX}asc": 1.2,
            f"{EXT_PREFIX}conf": 1.2, f"{EXT_PREFIX}cfg": 1.0, f"{EXT_PREFIX}ini": 0.8,
            f"{EXT_PREFIX}yaml": 1.1, f"{EXT_PREFIX}yml": 1.1, f"{EXT_PREFIX}toml": 1.0,
            f"{EXT_PREFIX}json": 0.9, f"{EXT_PREFIX}xml": 0.5, f"{EXT_PREFIX}properties": 0.9,
            f"{EXT_PREFIX}sql": 0.7, f"{EXT_PREFIX}pst": 1.4, f"{EXT_PREFIX}ost": 1.4,
            f"{EXT_PREFIX}log": -1.3, f"{EXT_PREFIX}md": -0.5, f"{EXT_PREFIX}bak": -0.6,
            f"{EXT_PREFIX}tmp": -0.4, f"{NAME_PREFIX}.env.": 1.6, f"{NAME_PREFIX}.env": 1.4,
            f"{NAME_PREFIX}id_rsa": 2.8, f"{NAME_PREFIX}id_ed25519": 2.8,
            f"{NAME_PREFIX}.netrc": 2.7, f"{NAME_PREFIX}.npmrc": 2.5,
            f"{NAME_PREFIX}.pgpass": 2.6, f"{NAME_PREFIX}credentials": 2.2,
            f"{NAME_PREFIX}secret": 2.4, f"{NAME_PREFIX}config": 0.9,
            f"{NAME_PREFIX}backup": 0.3,
        })
        return {
            "schema": MODEL_SCHEMA_VERSION,
            "note": "Ručně kalibrovaný lineární model, lze editovat, viz /reload.",
            "weights": weights,
            "vocabulary": {k: list(v) for k, v in DEFAULT_VOCABULARY.items()},
        }

    @staticmethod
    def _hash_payload(raw: str) -> str:
        """Vrátí krátký obsahový hash pro reprodukovatelnost a audit."""
        return "h" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]

    def save(self) -> None:
        """Uloží model do ``self.model_path`` (atomicky přes dočasný soubor)."""
        payload = {
            "schema": MODEL_SCHEMA_VERSION,
            "weights": self._weights,
            "vocabulary": {k: list(v) for k, v in self._vocabulary.items()},
        }
        text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
        try:
            self.model_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.model_path.with_suffix(".json.tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(self.model_path)  # prevalentní zápis: čtenář nikdy nevidí půlku
            self.MODEL_VERSION = self._hash_payload(text)
        except OSError as exc:
            logger.warning("Model se nepodařilo uložit do %s: %s", self.model_path, exc)

    def reload(self) -> bool:
        """Znovu načte model z disku (příkaz ``/reload`` ve skeneru).

        Returns:
            ``True`` při úspěchu, ``False`` když načtení selhalo a model zůstal.
        """
        if not self.model_path.exists():
            logger.warning("Reload: model %s neexistuje.", self.model_path)
            return False
        try:
            raw = self.model_path.read_text(encoding="utf-8")
            payload = json.loads(raw)
            if int(payload.get("schema", 0)) != MODEL_SCHEMA_VERSION:
                raise ValueError("nekompatibilní schema")
            self._apply_payload(payload)
            self.MODEL_VERSION = self._hash_payload(raw)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("Reload modelu selhal: %s", exc)
            return False

    def vocabulary(self) -> Mapping[str, tuple[str, ...]]:
        """Vrátí tabulku klíčových slov pro příznaky ``*_hits``."""
        return self._vocabulary

    def ext_weights(self) -> Mapping[str, float]:
        """Vrátí hmotnosti přípon (klíč přípony bez tečky)."""
        return self._ext_weights

    def name_weights(self) -> Mapping[str, float]:
        """Vrátí hmotnosti řetězců v názvu souboru (bez prefixu ``name:``)."""
        return self._name_weights

    def relative_bonus(self) -> float:
        """Bonusová konstanta pro soubor bez jakékoli odpovídající přípony/jména."""
        return self._relative_bonus

    # ------------------------------------------------------------------
    # Predikce
    # ------------------------------------------------------------------
    def _declared(self, features: Mapping[str, float]) -> str:
        """Rozhodne, jestli volající poslal ``ext_score``/``name_score`` sám.

        Vrací jedno z ``"none"``, ``"both"``, ``"ext"``, ``"name"``. Voláno jen
        z ``logits``, proto zvláštní metoda.
        """
        has_ext = "ext_score" in features
        has_name = "name_score" in features
        if has_ext and has_name:
            return "both"
        if has_ext:
            return "ext"
        if has_name:
            return "name"
        return "none"

    def logits(self, features: Mapping[str, float]) -> float:
        """Spočítá vážený součet s biasem a doplní substituty do chybějících polí."""
        total = self._weights.get("bias", 0.0)

        for name, value in features.items():
            # Položky ``ext:ppp`` a ``name:xyz`` nejsou přímo vážené příznaky;
            # rozpadly  se na skalární ``ext_score`` / ``name_score``.
            if name.startswith(EXT_PREFIX) or name.startswith(NAME_PREFIX):
                continue
            weight = self._weights.get(name)
            if weight is None:
                continue  # neznámý příznak model ignoruje
            total += weight * _squash(float(value))

        # Chybějící skalární odpovědi doplní nejlepší platná hodnota z tabulky.
        declared = self._declared(features)
        if declared not in ("ext", "both"):
            best_ext = max(
                (v for k, v in features.items() if k.startswith(EXT_PREFIX)),
                default=self._relative_bonus,
            )
            # Počítá se s hmotností skalárního příznaku (2.9), ne s původní vahou.
            total += self._weights.get("ext_score", 0.0) * (1.0 if best_ext > 0.0 else 0.0)

        if declared not in ("name", "both"):
            best_name = max(
                (v for k, v in features.items() if k.startswith(NAME_PREFIX)),
                default=0.0,
            )
            total += self._weights.get("name_score", 0.0) * (1.0 if best_name > 0.0 else 0.0)

        return total

    def predict(self, features: Mapping[str, float]) -> float:
        """Vrátí skóre v ``[0.0, 1.0]`` pro zadaný vektor příznaků.

        Args:
            features: Slovník číselných příznaků; ``ext_score`` / ``name_score``
                dostanou výhodu z tabulek, chybí-li.

        Returns:
            Pravděpodobnost „kritický soubor“ v ``[0.0, 1.0]``.
        """
        return _clamp(_sig(self.logits(features)), 0.0, 1.0)

    def predict_detail(self, features: Mapping[str, float]) -> PredictionResult:
        """Vrátí skóre, štítek podle prahu a verzi modelu."""
        score = round(self.predict(features), 4)
        label = "interesting" if score >= self.threshold else "normal"
        return PredictionResult(
            score=score,
            label=label,
            model_version=self.MODEL_VERSION,
        )

    def explain(self, features: Mapping[str, float]) -> dict[str, float]:
        """Vrátí příspěvek každého známého příznaku k logitu (pro ladění/UI)."""
        contributions: dict[str, float] = {}
        for name, value in features.items():
            weight = self._weights.get(name)
            if weight is None:
                continue
            contributions[name] = round(weight * _squash(float(value)), 4)
        return contributions


    def features_from_text(self, text: str, filename: str = "", suffix: str = "", relative_path: str = "") -> dict[str, float]:
        """Z přečteného vzorku sestaví celý vektor příznaků (pohodlné API).

        Args:
            text: Dekódovaný vzorek souboru (libovolná délka, ořízne se sám).
            filename: Název souboru, ze kterého se počítají ``name:`` příznaky.
            suffix: Přípona bez tečky pro ``ext:`` příznaky.
            relative_path: Relativní cesta pro ``path:`` příznaky.

        Returns:
            Slovník příznaků připravený pro ``predict``.
        """
        lowered = text.lower()
        features = _substitute_features(lowered)

        # Přípona: prefixový klíč se přidá jen při členství v tabulce.
        safe_suffix = suffix.lower().lstrip(".")
        if safe_suffix and safe_suffix in self._ext_weights:
            features[f"{EXT_PREFIX}{safe_suffix}"] = self._ext_weights[safe_suffix]

        # Jméno: projde se tabulka řetězců, započte nejdelší shoda.
        low_name = filename.lower()
        matched = [k for k in self._name_weights if k and k in low_name]
        if matched:
            best_key = max(matched, key=len)
            features[f"{NAME_PREFIX}{best_key}"] = self._name_weights[best_key]

        # Cesta: příznak pro lužníky a cesty jako .aws / .ssh.
        low_path = relative_path.lower()
        features["path_score"] = 1.0 if any(p in low_path for p in (".aws", ".ssh", ".config", "appdata", "library/keys")) else 0.0

        # Speciální slovní znaky.
        features["pem_header"] = 1.0 if "-----begin" in lowered else 0.0
        features["yaml_header"] = 1.0 if lowered.lstrip().startswith("---") else 0.0
        features["ini_section"] = 1.0 if lowered.lstrip().startswith("[") else 0.0
        features["ini_assignment"] = 1.0 if "=" in lowered[:4096] else 0.0
        features["json_like"] = 1.0 if lowered.lstrip().startswith(("{", "[")) else 0.0
        features["xml_like"] = 1.0 if lowered.lstrip().startswith("<?xml") else 0.0
        features["log_line"] = 1.0 if any(p in lowered[:2048] for p in ("error", "warn", "info", "debug")) else 0.0
        features["log_name"] = 1.0 if any(h in low_name for h in LOG_NAME_HINTS) else 0.0
        features["log_ext"] = 1.0 if safe_suffix in ("log", "out", "err") else 0.0
        features["source_code"] = 1.0 if safe_suffix in SOURCE_CODE_EXTS else 0.0
        features["markdown_like"] = 1.0 if safe_suffix in MARKDOWN_EXTS else 0.0
        features["vendor_path"] = 1.0 if any(s in low_path for s in VENDOR_PATH_SEGMENTS) else 0.0
        features["hidden_file"] = 1.0 if filename.startswith(".") else 0.0
        features["is_empty"] = 1.0 if not lowered.strip() else 0.0

        # Počty slov ze slovníku (kapováno na 5, aby stačilo málo výskytů).
        for key, words in self._vocabulary.items():
            if key not in self._weights:
                continue  # slovníková tabulka bez váhy nemá cenu
            features[key] = float(min(5, sum(lowered.count(w) for w in words)))

        return features