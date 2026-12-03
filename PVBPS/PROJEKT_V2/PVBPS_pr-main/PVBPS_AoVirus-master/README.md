# Toboggan Jump — Winter Remake

Desktopový remake klasické flashové hry **Toboggan Jump** (Wedü Design, 2002) v Pythonu a `pygame`.
Hra běží kompletně offline bez externích grafických či zvukových assetů (veškeré sprity a retro zvuky vznikají procedurálně za běhu) a má od začátku připravené čisté architektonické švy pro připojení budoucího offline background workeru a lokálního ML prediktoru.

## Rychlé spuštění

Požadavky: **Python 3.11+**

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

## Ovládání a mechanika hry

- **Jediná akce:** DRŽ `MEZERNÍK` nebo klikni a drž tlačítko **`GO!`** (případně kdekoli v herní ploše).
- Při držení se plní pruhovaný **power bar** a postava *pusheru* za saněmi se zapírá do sněhu.
- **PUSŤ** — saně s posádkou a kočkou sjedou po můstku a odrazí se do vzduchu:
  - **Málo síly:** saně spadnou ze svahu před obručí (`You Crashed!`).
  - **Moc síly:** saně přeletí vysoko nad obručí (`You Crashed!`).
  - **Správné okno:** posádka čistě proletí obručí, diváci zvednou ruce a oslavují (`You Made It!`).
- **Okno a zobrazení:** Okno se otevírá automaticky zvětšené podle rozlišení monitoru, lze jej libovolně roztahovat/maximalizovat se zachováním poměru stran 16:9 a klávesou **`F11`** (nebo **`Alt+Enter`**) přepínat na celou obrazovku.
- **6 kol + vánoční BONUS:** od 3. kola obruč hoří, postupně se prodlužuje vzdálenost a zužuje okno síly (6. kolo a bonus vyžadují přesné načasování). Po pádu ryska na power baru ukáže předchozí pokus a **Try Again** tě vrátí na stejné kolo.

## Mapa modulů

```text
.
├── main.py                 # Bootstrap, kontrola pygame, stavový automat (TITLE/ABOUT/PLAY/SUCCESS/CRASH/WIN)
├── game.py                 # Fyzika letu, křivka můstku, vyhodnocení okna síly, skóre, částice (bez závislosti na pygame)
├── render.py               # Procedurální pixelová grafika (480x270 -> dynamický viewport), HUD, syntéza zvuků z PCM bufferu
├── levels.py               # Datová definice 6 kol + vánočního bonusu (pozice obruče, okno síly, plameny, texty)
├── config.py               # Konstanty, cesty (pathlib), feature flagy (USE_REAL_WORKER = False), rotující logování
├── workers/
│   ├── __init__.py         # Export rozhraní worker vrstvy
│   └── base_worker.py      # Abstraktní BaseWorker (daemon vlákno + queue.Queue), StubWorker, WorkerManager s registrem
├── ml/
│   ├── __init__.py         # Export ML rozhraní
│   └── predictor.py        # Stub Predictor.predict(features) -> score (zatím náhodné skóre [0, 1])
├── data/                   # Rotující aplikační log (data/app.log) a složka data/worker_outputs/ pro výstupy workeru
├── requirements.txt        # Závislosti (pygame aktivní; scikit-learn a psutil připraveny zakomentované)
└── README.md               # Tato dokumentace
```

## Kam přesně napojit budoucí background worker a ML vrstvu

Architektura je navržena tak, aby se nová vrstva přidala bez zásahu do herní fyziky nebo vykreslování:

1. **Implementace ML modelu (`ml/predictor.py`):**
   - Odkomentuj `scikit-learn` v `requirements.txt` a nainstaluj jej.
   - Rozšiř třídu `Predictor` (nebo vytvoř podtřídu), aby v `__init__` načetla/inicializovala lokální model uložený v `config.DATA_DIR` a v metodě `predict(features: Mapping[str, float]) -> float` vracela reálné skóre z intervalu `[0.0, 1.0]`.

2. **Implementace konkrétního workeru (`workers/<muj_worker>.py`):**
   - Poděď třídu `BaseWorker` z `workers/base_worker.py`.
   - Implementuj metodu `step(self) -> WorkerResult | None` (případně hooky `on_start()` / `on_stop()`).
   - Ve `step()` proveď jednu atomickou dávku práce, ohodnoť příznaky přes `ml.Predictor`, výstupy ukládej do `self.output_dir` (tj. `data/worker_outputs/`) a vrať `WorkerResult`.
   - Vláknové řízení, pauzy, graceful shutdown i odchytávání všech výjimek (logovaných do `data/app.log`) obstarává bázová třída `BaseWorker` — výjimka z workeru nikdy neshodí game loop.

3. **Registrace a zapnutí (`workers/base_worker.py` + `config.py`):**
   - V `create_default_manager()` (nebo před voláním `worker_manager.start_all()` v `main.py`) zaregistruj nový worker pod klíčem `"real"`:
     ```python
     manager.register("real", lambda q, out_dir: MyRealWorker(result_queue=q, output_dir=out_dir))
     ```
   - Přepni feature flag v `config.py`:
     ```python
     USE_REAL_WORKER: bool = True
     ```
   - Stavový řádek v pravém dolním rohu herního HUD (`worker: běží` / `worker: nečinný`) i neblokující vyčítání fronty v `main.py` (`_poll_worker_safely`) začnou s novým workerem fungovat automaticky.
