"""Maskované detektory tajností a osobních údajů (hesla, klíče, tokeny, PII).

CO TO DĚLÁ
    Nad dekódovaným vzorkem textu hledá vzory, které typicky znamenají
    uživatelsky kritická data: hesla a klíče v konfiguracích, privátní klíče,
    e-mailové přihlašovací kombinace, platební čísla, IBAN, telefon, osobní
    identifikátory. Každou nalezenou hodnotu MASKUJE (``j•••@x.com``), aby
    se report dal poslat po síti bez odhalení celých tajností.

CO SE NESMÍ ROZBIT
    - ``scan_text()`` nikdy nesmí vyhodit výjimku: chybný vzor se přeskočí.
    - Výstup má stabilní pořadí (řazeno podle ``kind`` a ``offset``), aby byl
      report reprodukovatelný a šel snadno diffovat.

ZÁMĚRNÉ ROZHODNUTÍ: MASKOVÁNÍ UŽ PŘI NÁLEZU
    Hodnota se maskuje hned v ``RuleHit``, ne až při odesílání. Co se do
    paměti dostane syrové, je jen krátký ``masked`` bez prostředku; polovina
    hodnoty na začátku nestačí, proto se u dlouhých nechá vidět jen začátek
    a konec jako rozpoznávací vodítko.

ZÁMĚRNÉ ROZHODNUTÍ: TEXT PŘEDPOKLÁDÁ MALE PÍSMENA
    Volající předává text s ``.lower()``. Vzory hesel a klíčů jsou proto psané
    malými písmeny; číslice a masky z ťuhýků na velikosti nejsou závislé.

PŘEDKOMPILOVANÉ VZORY
    Všechny ``re.Pattern`` objekty se sestavují při importu modulu, ne při
    každém souboru. Kompilace tisíckrát je řádově dražší než samotné hledání.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Final

# ---------------------------------------------------------------------------
# Pomocné maskovací funkce
# ---------------------------------------------------------------------------
# Znak, kterým se maskuje — Unicode bullet, v JSON projde bez escapování.
MASK_CHAR: Final[str] = "\u2022"


def _first_group(match: re.Match[str]) -> tuple[str, int]:
    """Vrátí první neprázdný parciální záchyt a jeho pozici.

    Pravidla mají alternativy (uvozovky, apostrof, bez obalu) a potřebujeme
    hodnotu ze skupiny, která skutečně zabrala, se správným offsetem.

    Args:
        match: Nalezená shoda s alternujícími skupinami.

    Returns:
        Dvojice ``(hodnota, offset)``; u nikdy neplné alternativy celý text.
    """
    # Prochází se skupiny 1..N a bere se první, která není prázdná
    for index in range(1, (match.re.groups or 0) + 1):
        candidate = match.group(index)
        if candidate:
            return candidate, match.start(index)
    # Záloha pro vzory bez skupin
    return match.group(0), match.start()


def _mask_value(value: str, keep: int = 2) -> str:
    """Zamaskuje hodnotu: první znaky vidět, prostředek tečkami.

    Args:
        value: Syrová hodnota k zamaskování.
        keep: Kolik prvních znaků nechat viditelných (max. 4).

    Returns:
        Maskovaný řetězec nebo značka ``(short)`` u příliš krátkých.
    """
    keep = min(keep, 4)
    if len(value) <= keep:
        # Krátké hodnoty by se maskováním ztratily úplně, označíme je.
        return "(short)"
    # Zbytek za viditelným prefixem se nahradí tečkami, délka zůstane.
    return value[:keep] + MASK_CHAR * (len(value) - keep)


def _mask_email(local: str, domain: str) -> str:
    """Zamaskuje e-mail: první znak lokální části a doména zůstanou."""
    # Doména je sama o sobě veřejná; skrývá se jen jméno (často jméno a příjmení).
    head = local[:1] if local else ""
    return f"{head}{MASK_CHAR * max(1, len(local) - 1)}@{domain}"


def _mask_middle(value: str, head: int = 4, tail: int = 4) -> str:
    """Nechá začátek i konec (číslo karty/IBAN) a maskuje prostředek."""
    # Příliš krátkou hodnotu přenechá základnímu maskování
    if len(value) <= head + tail:
        return _mask_value(value, 1)
    return value[:head] + MASK_CHAR * (len(value) - head - tail) + value[-tail:]


@dataclass(frozen=True, slots=True)
class RuleHit:
    """Jeden nalezený vzor v souboru."""

    kind: str        # název kategorie, např. ``password``
    severity: float  # váha 0..1, kde 1 = „toto je tajemství“
    masked: str      # bezpečný vzorek hodnoty pro report
    offset: int      # pozice v textu (prvního znaku hodnoty)


# ---------------------------------------------------------------------------
# Slovník vzorů
# ---------------------------------------------------------------------------
# Každý vzor má jméno kategorie ve výsledku, váhu a maskovací funkci nad
# skupinou z regexu. Pořadí je od nejzávažnějšího po nejméně závažné.

# Privátní klíče: hlavička PEM; hodnota není potřeba, samotná hlavička je důkaz.
PEM_HEADER: Final[re.Pattern[str]] = re.compile(
    r"-----begin (?:rsa |ec |dsa |openssh |pgp |encrypted )?private key"
)

# Dvojice klíč=hodnota pro hesla. Mezery kolem ``=`` nebo ``:``, citace nebo ne.
PASSWORD_KV: Final[re.Pattern[str]] = re.compile(
    r"""(?:password|passwd|pwd|heslo|passphrase|pass)\s*:?=\s*"""
    r"""(?:"([^"\n]{3,})"|'([^'\n]{3,})'|([^\s;,'"#]{3,}))"""
)

# Starobylý unixový shadow formát: ``user:$2b$10$hash:...``
SHADOW_LINE: Final[re.Pattern[str]] = re.compile(
    r"^\w[\w.-]*:\$[1256yq]\$[^\n:]{15,}:", re.MULTILINE
)

# API klíče a tokeny přiřazené ke klíči
API_KEY_KV: Final[re.Pattern[str]] = re.compile(
    r"""(?:api[_-]?key|apikey|client[_-]?secret|access[_-]?token|refresh[_-]?token|api[_-]?secret)"""
    r"""\s*:?=\s*(?:"([^"\n]{6,})"|'([^'\n]{6,})'|([^\s;,'"#]{6,}))"""
)

# JWT: tři base64url části oddělené tečkami, první začíná ``eyJ``
BEARER_JWT: Final[re.Pattern[str]] = re.compile(r"\b(eyJ[\w-]{8,}(?:\.[\w-]{8,}){1,2})")

# Bearer token v hlavičce
BEARER: Final[re.Pattern[str]] = re.compile(r"\bbearer\s+([\w.\-]{16,})")

# Připojovací řetězce s přihlášením: ``postgres://user:heslo@host``
CONNECTION_URL: Final[re.Pattern[str]] = re.compile(
    r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|amqp|ftp|sftp|smb|smtp)"
    r"://[^\s:@/]+:([^\s@/]{3,})@[\w.-]+"
)

# Řádky prostředí typu ``DB_PASSWORD=neco`` — i mimo klíč=hodnota pravidlo
ENV_LINE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Z_][A-Z0-9_]*(?:SECRET|PASSWORD|TOKEN|KEY)[A-Z0-9_]*)=(.{3,})$", re.MULTILINE
)

# Platební karty: 13–19 číslic, mezery/pomlčky uvnitř povolené
CARD: Final[re.Pattern[str]] = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")

# IBAN: český a evropský tvar, mezery jen na hranicích skupin
IBAN: Final[re.Pattern[str]] = re.compile(
    r"\b[A-Z]{2}\d{2}[ ]?(?:[A-Z]{4}[ ]?\d{4}(?:[ ]?\d{4}){1,7})\b"
)

# E-maily
EMAIL: Final[re.Pattern[str]] = re.compile(r"\b([\w.+-]+)@((?:[\w-]+\.)+[a-z]{2,})\b")

# Telefon v mezinárodním formátu: +420 123 456 789 a pod.
PHONE: Final[re.Pattern[str]] = re.compile(r"\b\+\d{1,3}[ ]?\d{2,4}(?:[ ]?\d{2,4}){2,4}\b")

# Osobní identifikátory: rodné číslo ČR, SSN USA, datum narození (textově)
RODNE_CISLO: Final[re.Pattern[str]] = re.compile(r"\b\d{2}[01]\d[0-3][1-9]\d{3,4}\b")
SSN: Final[re.Pattern[str]] = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
DOB_LABEL: Final[re.Pattern[str]] = re.compile(
    r"(?:datum narození|date of birth|birthdate|dob)\s*:?\s*([\d./-]{6,10})"
)

# Slabé, ale časté signály — obecné ``secret:`` a ``token:``
GENERIC_SECRET: Final[re.Pattern[str]] = re.compile(
    r"""(?:secret|token|credentials?)\s*:?=\s*(?:"([^"\n]{8,})"|([^\s;,'"#]{8,}))"""
)


def _luhn_ok(digits: str) -> bool:
    """Ověří číslo karty Luhnovým algoritmem (poslední číslice = kontrolní)."""
    total = 0
    # Posouvá se zprava doleva, každá druhá číslice se násobí dvěma.
    for index, char in enumerate(reversed(digits)):
        if not char.isdigit():
            continue
        value = int(char)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def scan_text(text: str, emit_phone: bool = True, emit_iban: bool = True) -> list[RuleHit]:
    """Projde text všemi pravidly a vrátí stabilně seřazené nálezy.

    Args:
        text: Dekódovaný (a lowercase) vzorek souboru.
        emit_phone: Zda hlásit telefonní čísla (volitelné kvůli šumu).
        emit_iban: Zda hlásit IBAN (volitelné u účetních exportů).

    Returns:
        Seznam ``RuleHit`` seřazený podle kategorie a pozice. Prázdný = nic.
    """
    hits: list[RuleHit] = []

    # 1) Privátní klíče — nejsilnější signál, samotná hlavička stačí
    for match in PEM_HEADER.finditer(text):
        hits.append(RuleHit("private_key", 1.0, match.group(0)[:24] + "…", match.start()))

    # 2) Unix shadow soubor — celá hlavička, jméno uživatele zůstane
    for match in SHADOW_LINE.finditer(text):
        hits.append(RuleHit("shadow_hash", 0.95, match.group(0)[:32] + "…", match.start()))

    # 3) Přihlašovací údaje v URL
    for match in CONNECTION_URL.finditer(text):
        hits.append(RuleHit("connection_password", 0.9, _mask_value(match.group(1), 2), match.start(1)))

    # 4) Hesla v klíč=hodnota
    for match in PASSWORD_KV.finditer(text):
        value, offset = _first_group(match)
        # Krátké hodnoty (pod 3 znaky) jsou obvykle jen reference, ne heslo
        if len(value) >= 3:
            hits.append(RuleHit("password", 0.85, _mask_value(value, 2), offset))

    # 5) API klíče a secrety
    for match in API_KEY_KV.finditer(text):
        value, offset = _first_group(match)
        # Kratší než 6 znaků je spíš název proměnné
        if len(value) >= 6:
            hits.append(RuleHit("api_key", 0.9, _mask_value(value, 4), offset))

    # 6) JWT a bearer tokeny
    for match in BEARER_JWT.finditer(text):
        # JWT má v hlavičce base64 JSON, ukážeme jen začátek a konec
        hits.append(RuleHit("jwt", 0.8, _mask_middle(match.group(1), 4, 4), match.start(1)))
    for match in BEARER.finditer(text):
        hits.append(RuleHit("bearer_token", 0.75, _mask_value(match.group(1), 4), match.start(1)))

    # 7) Prostředí s tajemstvím v názvu proměnné
    for match in ENV_LINE.finditer(text):
        value = match.group(2).strip().strip("'\"")
        # Hodnota musí něco obsahovat, jinak je to jen prázdné nastavení
        if len(value) >= 3:
            hits.append(RuleHit("env_secret", 0.7, _mask_value(value, 2), match.start(2)))

    # 8) Obecné ``secret:`` / ``token:``
    for match in GENERIC_SECRET.finditer(text):
        value, offset = _first_group(match)
        if len(value) >= 8:
            hits.append(RuleHit("generic_secret", 0.55, _mask_value(value, 4), offset))

    # 9) Platební karty — jen když projdou Luhnem, ať se nehlásí náhodná čísla
    for match in CARD.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        # Rozsah délek karet a Luhnova zkouška
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            hits.append(RuleHit("card_number", 0.8, _mask_middle(digits, 4, 4), match.start()))

    # 10) IBAN — nepovinné, české jsou CZ + 2 kontrolní + 4 banka
    if emit_iban:
        for match in IBAN.finditer(text):
            clean = re.sub(r"\s", "", match.group(0))
            hits.append(RuleHit("iban", 0.45, _mask_middle(clean, 4, 4), match.start()))

    # 11) E-maily — osobní údaj, váha nižší
    for match in EMAIL.finditer(text):
        hits.append(RuleHit("email", 0.3, _mask_email(match.group(1), match.group(2)), match.start()))

    # 12) Telefony — nepovinné kvůli šumu v logech
    if emit_phone:
        for match in PHONE.finditer(text):
            # Mezinárodní číslo musí mít aspoň 9 číslic, jinak to není telefon
            if len(re.sub(r"\D", "", match.group(0))) >= 9:
                hits.append(RuleHit("phone", 0.25, _mask_middle(match.group(0), 4, 2), match.start()))

    # 13) Rodné číslo (CZ) a SSN (US)
    for match in RODNE_CISLO.finditer(text):
        hits.append(RuleHit("national_id", 0.4, _mask_middle(match.group(0), 4, 2), match.start()))
    for match in SSN.finditer(text):
        hits.append(RuleHit("ssn", 0.45, _mask_middle(match.group(0), 3, 2), match.start()))

    # 14) Datum narození (textová značka)
    for match in DOB_LABEL.finditer(text):
        hits.append(RuleHit("date_of_birth", 0.3, match.group(1), match.start(1)))

    # Stabilní pořadí: podle kategorie, pak podle pozice
    hits.sort(key=lambda hit: (hit.kind, hit.offset))
    return hits


def summarize(hits: list[RuleHit]) -> dict[str, int]:
    """Spočítá počty nálezů podle kategorie (pro souhrn v reportu)."""
    counts: dict[str, int] = {}
    # Jednoduchá agregace, klíč = kategorie
    for hit in hits:
        counts[hit.kind] = counts.get(hit.kind, 0) + 1
    return counts


def max_severity(hits: list[RuleHit]) -> float:
    """Vrátí nejvyšší váhu mezi nálezy (0.0 když nic není)."""
    # ``max`` nad generátorem, výchozí hodnota pro prázdný seznam
    return max((hit.severity for hit in hits), default=0.0)