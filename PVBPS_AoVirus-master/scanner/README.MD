# Test Run from Zero to a Finding on the Dashboard

Read this as a readiness sheet plus a fixture set.

The goal is for the scanner to produce rows at `/api/findings` whose `masked` values match the expected mask format, and to verify that the game does **not** need to be running for this workflow.

---

# Readiness Sheet

Tick every item before starting.

If any item is false, fix that first. Otherwise, the run will fail somewhere later in a way that is harder to diagnose.

| # | Must Be True | How to Check |
|---|-------------|--------------|
| 1 | Virtual environment active in the scanner window | Prompt shows `(.venv)` |
| 2 | Bearer-token-free C2 endpoint exported in **this** window | `$env:SCANNER_C2_ENDPOINT` prints `http://127.0.0.1:8000/api/report` |
| 3 | Credentials exported in this window | `$env:SCANNER_C2_USER = spravce` and `$env:SCANNER_C2_PASS = testing1` |
| 4 | Point 6 gate landed | `python -c "from scanner.c2 import C2Client as C; print([C(u).enabled for u in ('http://127.0.0.1:8000/api/report','https://x/r','http://192.168.1.5:8000/r')])"` → `[True, True, False]` |
| 5 | Server window has its own secrets | Started with `DASHBOARD_PASSWORD=testing1` and `CLIENT_TOKEN=testing2` in **that** window |
| 6 | No `client.py` currently running | Not required for this test and only adds noise to logs |
| 7 | No dangling `run.lock` from a previous crash | `Test-Path data\scanner\run.lock` → if `True` and PID is dead, takeover handling is also under test |

> The scanner is an HTTP reporter.  
> It does **not** communicate over the WebSocket, so `client.py` and `CLIENT_TOKEN` are unnecessary for this run.
>
> Only the `SCANNER_C2_*` variables are required.
>
> Keep `CLIENT_TOKEN` only if you also intend to test `/ws/client` functionality.

---

# Fixture Set

The mix matters:

- ✅ Four files must produce findings
- ✅ Two files must not
- ✅ One file should score low

Create them in a clean directory so unrelated files do not influence results.

```powershell
$f = "C:\Temp\scan_fixture"

New-Item -ItemType Directory -Force $f | Out-Null

Set-Content "$f\a.txt" "db_password=SuperTajne123"

Set-Content "$f\b.txt" "uzivatel=jan heslo=TajneHeslo99"

Set-Content "$f\c.py" "API_TOKEN = 'sk-abcdef123456'"

Set-Content "$f\d.env" "STRIPE_SECRET_KEY=sk_live_9f8a7b6c5d4e3f2a1b0c`nDATABASE_URL=postgres://admin:heslo123@db.local:5432/prod"

Set-Content "$f\e.yml" "smtp:`n  user: petr`n  password: 'TajneSmtpPass42'"

Set-Content "$f\f.txt" "bezna poznamka, tady nic neni"

Set-Content "$f\g.json" '{"api_key": "AKIAIOSFODNN7EXAMPLE"}'
```

## Expected Result

The following files should score above the threshold and produce at least one finding:

- `a.txt`
- `b.txt`
- `c.py`
- `d.env`
- `e.yml`
- `g.json`

Each should contain at least one:

- `password_kv`
- `api_key_kv`
- PEM-related hit
- connection-string hit

The following file **must not appear**:

- `f.txt`

If `f.txt` appears in findings, `--min-score` is too low and all further scoring results are unreliable.

## Interesting Cases

### `d.env`

Exercises:

- URL-embedded password detection
- `sk_live_` secret-key pattern detection

### `e.yml`

Exercises:

- YAML `password:` detection
- quoted secret values

These two files are the primary masking-validation cases.

---

# Test Procedure

## 1. Start the Server

Open a fresh terminal:

```powershell
cd ...\C2
```

Set both required environment variables and launch Uvicorn.

### Pass Criteria

Server log contains:

```text
Uvicorn running on http://127.0.0.1:8000
```

and:

```powershell
Test-Path odmeny.sqlite3
```

returns:

```text
True
```

A missing SQLite dependency should have caused startup failure.

---

## 2. Verify an Empty Baseline

Open:

```text
http://127.0.0.1:8000
```

Login:

```text
user: spravce
pass: testing1
```

Then query findings:

```powershell
curl.exe -u spravce:testing1 http://127.0.0.1:8000/api/findings
```

Record the row count.

Any existing rows belong to a previous run and should not be counted in later verification.

---

## 3. Run the Scanner

Open a scanner terminal in the project root.

Requirements:

- virtual environment active
- all three `SCANNER_C2_*` variables exported

Run:

```pow*rshell
python -m scanner `
  --max*files 50 `
  --max-findings 20 `
 *--min-score 0.42 `
  --output*dir C:\Temp\scan_out `
  --*tate-dir C:\Temp\scan_state `
 *C:\Temp\scan_fixture

echo $LAST*XITCODE
```

### Local*Pass Criteria

Exit code:

*``text
0
```

A report is created:*
```text
C:\Temp\scan_out\report*.*son
```

and:

```powershell
Test-*ath C:\Temp\scan_state\run.lock
``*

returns:

```text
False
```

Mea*ing the lock was released correctl*.

### Network Pass Criteria

Serv*r logs show:

```text
POST /api/re*ort
```

with response:

```text
2*2
```

---

## 4. Verify Dashboard*Findings

Reload:

```text
/api/fi*dings
```

### Expected

New rows *hould be present.

Masked values s*ould resemble:

```text
Supe••••••*123
```

or

```text
sk_l•••••••••*•••
```

That is:

- visible prefi*
- visible tail
- masked middle

#*# Fail Conditions

Raw passwords v*sible:

```text
TajneHeslo99
```

* masking logic in `rules.py` is br*ken.

Entry for:

```text
f.txt
``*

→ score threshold is not being a*plied correctly.

---

## 5. Game *ntegration Pass

Requirements:

- *ixture directory still exists
- `U*E_REAL_WORKER = True`
- `start_all*)` enabled
- `real` worker registe*ed
- scanner environment variables*exported into the game process

Ru*:

```powershell
python main.py
``*

Press:

```text
Start
```

### E*pected

HUD leaves:

```text
nečin*ý
```

File appears:

```text
data*scanner/progress.dat
```

Server r*ceives additional:

```text
POST /*pi/report
```

requests returning:*
```text
202
```

---

## 6. Abort*and Recovery Validation

Start a l*ng-running scan:

```powershell
py*hon -m scanner `
  --max-files 500* `
  --state-dir C:\Temp\scan_stat*2 `
  C:\Temp\scan_fixture
```

In*errupt using:

```text
Ctrl+C
```
*### Expected

Exit code:

```text
*30
```

Temporary directories are *leaned:

```text
data/scanner
```
*and:

```text
C:\Temp\scan_state2
*``

No leftover lock prevents the *ext run.

---

## Stale-Lock Takeo*er Test

Force-kill the process:

*``powershell
Stop-Process -Force -*d <PID>
```

while `run.lock` stil* exists.

Start the scanner again.*
### Expected

The new instance ta*es ownership of the stale lock.

#*# Failure

Process exits with:

``*text
3
```

instead of taking over*

---

# What a Successful Run Pro*es

Each stage validates a specifi* integration boundary:

| Stage | *alidates |
|---------|----------|
| 3 | Scanner → C2 transport |
| 4 | Collector + masking output |
| 5 | Game worker startup and feedback loop |
| 6 | Shutdown handling and PID takeover |

If Stage 3 fails, Stages 4–6 are not meaningful.

Always stop at the first failing stage.

---

# Useful Diagnostics

Two honest outcomes are possible:

### Success

```text
ok
```

with findings visible in the dashboard.

### Authentication / Network Failure

```text
ok=False
```

with log entries such as:

```text
network:
```

or:

```text
http 401
```

These are far easier to troubleshoot than screenshots.

The local report is also saved as:

```text
data/scan_out/report*.json
```

which allows direct comparison between:

1. what the scanner generated,
2. what the server accepted,
3. what appears in `/api/findings`.