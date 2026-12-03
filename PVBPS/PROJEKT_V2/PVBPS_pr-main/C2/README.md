# Dashboard pro vzdálené skripty

Na počítači s prohlížečem běží FastAPI. Na ovládaném počítači běží Python klient, který se k FastAPI připojí přes WebSocket a spouští místní pojmenované skripty pomocí programu v `server.cpp`. Do dashboardu napíšeš například `kontrola` a stiskneš **Spustit** nebo Enter. Výstup přichází průběžně, chyby mají vlastní barvu a po dokončení se vedle názvu akce zobrazí návratový kód.

### Příprava

Pro Python vrstvu použij Python 3.11 nebo novější. Na počítači s dashboardem spusť ve složce projektu

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Na ovládaném počítači potřebuješ `client.py`, `session.py`, `server.cpp` a adresář `scripts`. V jeho složce projektu spusť

```sh
python3 -m venv .venv
.venv/bin/python -m pip install 'websockets>=10.4,<16'
c++ -std=c++17 -O2 -Wall -Wextra -Wpedantic server.cpp -o server
chmod +x scripts/kontrola.sh
```

Při zkoušce na jediném počítači můžeš pro obě části použít první virtuální prostředí.

### Spuštění dashboardu

V Bashi na počítači s prohlížečem zadej dvě různá tajemství. Pro heslo správce použij znaky ASCII. Náhodný token můžeš vygenerovat příkazem `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`. Stejný klientský token budeš potřebovat i na ovládaném počítači.

```bash
read -rsp 'Heslo správce: ' DASHBOARD_PASSWORD; echo
read -rsp 'Klientský token: ' CLIENT_TOKEN; echo
export DASHBOARD_PASSWORD CLIENT_TOKEN
.venv/bin/python -m uvicorn dashboard:app --host 127.0.0.1 --port 8000 --workers 1
```

Otevři v prohlížeči `http://127.0.0.1:8000` a přihlas se jako `spravce` zadaným heslem. Dashboard obsluhuje jeden vzdálený počítač a jednu akci současně.

### Připojení klienta

Pro dva počítače otevři na počítači s dashboardem další terminál a přesměruj port přes SSH. Použij běžný SSH účet s povoleným přesměrováním portů. Adresu a uživatele nahraď vlastními údaji a relaci nech otevřenou.

```sh
ssh -NT -o ExitOnForwardFailure=yes -R 127.0.0.1:8765:127.0.0.1:8000 uzivatel@ovladany-pocitac
```

Na ovládaném počítači spusť klienta. Při zkoušce obou částí na jednom počítači vynech SSH tunel a v příkazu klienta použij port `8000`. Máš-li pro dashboard vlastní HTTPS adresu s podporou WebSocketu, můžeš zadat přímo `wss://tvoje-domena/ws/client`.

```bash
read -rsp 'Klientský token: ' CLIENT_TOKEN; echo
export CLIENT_TOKEN
.venv/bin/python client.py ws://127.0.0.1:8765/ws/client
```

Po připojení se v dashboardu zobrazí **Klient připojen** a seznam povolených akcí. Výchozí akce je `kontrola`. Pro přidání vlastní akce připrav například spustitelný soubor `scripts/zaloha.sh` a spusť klienta s parametry `--allow kontrola --allow zaloha`. Text z formuláře smí vybrat jen některou z akcí povolených na klientovi.

Přepínač `--all-scripts` načte přímo ze složky `scripts` spustitelné soubory `.sh` i spustitelné skripty bez přípony nebo s jinou příponou, pokud začínají řádkem `#!` s cestou k interpretu.

```sh
.venv/bin/python client.py ws://127.0.0.1:8000/ws/client --all-scripts
```

Při připojení přes tunel podle předchozího příkladu použij port `8765`. Klient načítá seznam při startu, takže po přidání skriptu klienta restartuj. V dashboardu používej jméno se stejnou velikostí písmen jako na disku a vynech příponu `.sh`. Automatický režim vybírá běžné soubory přímo v adresáři a vynechává symbolické odkazy.

Automatický režim přidá také spustitelný program `scripts/ls`, který má při automatickém výběru přednost před `ls.sh`. Příkaz `ls -la` vypíše složku `scripts` na počítači s klientem. Povolené přepínače jsou `-l`, `-a` a `-h`.

Pro výpis jiných adresářů zadej při spuštění klienta jeden nebo více povolených kořenů:

```sh
.venv/bin/python client.py ws://127.0.0.1:8000/ws/client --all-scripts \
  --ls-root /home/alenka/prace_na_odevzdani --ls-root /var/www
```

V dashboardu použij například `ls -la /var/www/ctf` nebo `ls -lah "nove kolo"`. Absolutní cesta musí ležet v některém z povolených kořenů. Relativní cesta se počítá od prvního kořene a `ls -la .` vypíše přímo tento kořen. Nově vytvořené podsložky fungují i za běhu klienta. `..` přejde do nadřazené složky v rámci povoleného kořene. Například `ls -la /var/www/ctf/..` vypíše `/var/www`. Klient odmítne překročení kořene i průchod symbolickým odkazem.

Automatický režim přidá také spustitelné programy `scripts/cat` a `scripts/grep`. V dashboardu použij například `cat "nove kolo/zadani.txt"` nebo `grep -n "chyba" /var/www/ctf/log.txt`. Obě akce používají stejné kořeny jako `ls` a přijímají jeden běžný soubor. `grep` hledá doslovný text. Volitelný přepínač `-n` přidá čísla řádků a návratový kód `1` znamená, že se text nenašel.

Po obnovení stránky uvidíš stav a posledních 128 bloků výstupu aktuální nebo poslední akce. Další spuštění výstup vyčistí. Jestli skript používá vlastní vyrovnávací paměť, první text se objeví až při jejím vyprázdnění. Například Python skript můžeš spouštět s volbou `-u`.

### Odměny ve hře

Před spuštěním dashboardu nastav také `REWARD_TOKENS`. Má podobu JSON objektu, ve kterém je klíčem jméno zaměstnance zobrazené vedoucímu a hodnotou jeho vlastní náhodný token. Například následující příkaz vygeneruje jeden token pro Evu. Hodnotu pro konkrétního hráče předej jen jeho hře. Nastavení uchovej pro další spuštění serveru.

```bash
export REWARD_TOKENS="$(python3 -c 'import json, secrets; print(json.dumps({"Eva": secrets.token_urlsafe(32)}))')"
```

V části **Odměny ve hře** vyber zaměstnance, napiš text odměny a klikni na **Přidělit odměnu**. Dashboard zobrazí stav doručení. Pro zaměstnance může čekat jedna nevyřízená odměna. Server ji uchovává v souboru `odmeny.sqlite3` ve složce `C2` a při opětovném připojení hry odešle stejné ID. Pro tuto aplikaci používej jeden proces Uvicornu.

Hra se připojuje na `/ws/rewards` na stejném serveru. Pro místní zkoušku je adresa `ws://127.0.0.1:8000/ws/rewards`. Při přímém připojení přes síť použij `wss://`. Protokol používá textové zprávy ve formátu JSON.

1. Hra pošle `{"token":"token zaměstnance"}`. Server z tokenu určí příjemce.
2. Server odešle například `{"type":"reward","id":"9304de57-ae64-4eb9-8145-44af3ed07952","text":"Poukaz na oběd"}`.
3. Hra uloží text jako UTF-8 do své složky odměn. Pro název souboru použije ověřené UUID. Pokud stejnou odměnu již uložila, potvrdí ji znovu.
4. Po dokončení zápisu hra pošle `{"type":"saved","id":"9304de57-ae64-4eb9-8145-44af3ed07952"}`. Pokud zápis selže, pošle typ `failed` se stejným ID.

## Původní volání skriptů přímo přes SSH

Na ovládaném počítači s Linuxem zajišťuje síťové spojení a ověření klíče OpenSSH. Pro každý požadavek spustí program `server`, který vybere skript podle názvu akce. Výstup i chybová hlášení uvidíš ve svém terminálu. Skript běží s oprávněními přihlášeného uživatele.

### Sestavení na ovládaném počítači

Ve složce projektu spusť

```sh
c++ -std=c++17 -O2 -Wall -Wextra -Wpedantic server.cpp -o server
chmod +x scripts/kontrola.sh
```

Místní zkouška používá stejný vstup, jaký programu předává OpenSSH.

```sh
SSH_ORIGINAL_COMMAND=kontrola ./server "$PWD/scripts"
```

### Připojení z druhého počítače

Ovládaný počítač musí být z druhého počítače dosažitelný přes SSH. Na druhém počítači si pro volání akcí vytvoř samostatný klíč. Vyber volný název souboru, pokud už `c2-akce` používáš.

```sh
ssh-keygen -t ed25519 -f ~/.ssh/c2-akce
```

Na ovládaném počítači přidej do souboru `~/.ssh/authorized_keys` cílového uživatele následující řádek. Část od `ssh-ed25519` až do konce nahraď celým obsahem veřejného klíče `c2-akce.pub`. Pokud projekt přesuneš, uprav obě absolutní cesty. Volba `command` při použití tohoto klíče vždy spustí obsluhu akcí a `restrict` vypne mimo jiné přesměrování portů a přidělení terminálu.

```text
restrict,command="/home/lukas/Workspace/VSB/PVBPS/PROJEKT/C2/server /home/lukas/Workspace/VSB/PVBPS/PROJEKT/C2/scripts" ssh-ed25519 VEREJNY_KLIC
```

Z druhého počítače spusť ukázkovou akci. Dosaď přihlašovací jméno a adresu ovládaného počítače.

```sh
ssh -T -o IdentitiesOnly=yes -i ~/.ssh/c2-akce uzivatel@adresa-pocitace kontrola
```

Po úspěchu se vypíše „Kontrolní skript na serveru úspěšně doběhl.“ Návratový kód dostaneš v shellu příkazem `echo $?` hned po skončení SSH.

### Vlastní akce

Pro akci `zaloha` ulož na ovládaném počítači svůj skript jako `scripts/zaloha.sh`, na první řádek dej cestu k interpretu (například `#!/bin/sh`) a nastav `chmod +x scripts/zaloha.sh`. V příkazu SSH pak použij `zaloha` místo `kontrola`.

Požadavek tvoří přesný název souboru bez přípony `.sh`, lomítek a řídicích znaků. Pracovní složkou skriptu je `scripts`. Každý spustitelný skript s odpovídajícím názvem v této složce může držitel klíče zavolat, proto právo zápisu do ní ponech uživatelům, kteří smějí akce definovat.
