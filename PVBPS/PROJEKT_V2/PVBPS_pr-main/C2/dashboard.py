import asyncio
import os
import secrets
import sqlite3
from pathlib import Path

from contextlib import closing
from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from rewards import Rewards
from session import Session, valid_action


def secret(name):
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Před spuštěním nastav {name}.")
    return value.encode()


PASSWORD = secret("DASHBOARD_PASSWORD")
CLIENT_TOKEN = secret("CLIENT_TOKEN")
if secrets.compare_digest(PASSWORD, CLIENT_TOKEN):
    raise RuntimeError("Pro dashboard a klienta nastav různá hesla.")
STATIC = Path(__file__).resolve().parent / "static"
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
session = Session()
rewards = Rewards(os.environ.get("REWARD_TOKENS", "{}"), STATIC.parent / "odmeny.sqlite3", (PASSWORD, CLIENT_TOKEN))
basic = HTTPBasic()


def operator(credentials: HTTPBasicCredentials = Depends(basic)):
    if credentials.username != "spravce" or not secrets.compare_digest(credentials.password.encode(), PASSWORD):
        raise HTTPException(401, "Chybné přihlášení.", headers={"WWW-Authenticate": "Basic"})


@app.get("/", dependencies=[Depends(operator)])
async def dashboard():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"})


@app.get("/api/events", dependencies=[Depends(operator)])
async def events():
    return StreamingResponse(session.events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


class RewardRequest(BaseModel):
    player: str
    text: str


@app.get("/api/rewards", dependencies=[Depends(operator)])
async def reward_players():
    return rewards.players()


@app.post("/api/rewards", status_code=201, dependencies=[Depends(operator)])
async def award(body: RewardRequest, request: Request):
    if request.headers.get("x-dashboard") != "1":
        raise HTTPException(403, "Požadavek musí přijít z dashboardu.")
    return await rewards.assign(body.player, body.text)


@app.websocket("/ws/rewards")
async def game_rewards(ws: WebSocket):
    await rewards.connect(ws)


class RunRequest(BaseModel):
    action: str


@app.post("/api/run", status_code=202, dependencies=[Depends(operator)])
async def run(body: RunRequest, request: Request):
    if request.headers.get("x-dashboard") != "1":
        raise HTTPException(403, "Požadavek musí přijít z dashboardu.")
    try:
        await session.start(body.action)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except RuntimeError as error:
        raise HTTPException(409, str(error)) from error
    return {"accepted": True}

class ReportFile(BaseModel):
    """Jeden nalezený soubor, jak ho posílá scanner/c2.py."""
    path: str = Field(min_length=1, max_length=4096)
    score: float = 0.0
    hits: list[dict] = []


class ReportRequest(BaseModel):
    """Obálka dávky. Verze musí sedět, jinak spoluprotokol neznáme."""
    v: int = Field(default=1, ge=1, le=1)
    cmd: str = "report"
    batch_id: str = Field(default="", max_length=32)
    files: list[ReportFile] = []


# Stejný strop jako MAX_FILES_PER_BATCH ve scanner/c2.py – delší dávku ořežeme.
MAX_REPORT_FILES = 200
# Povolený rozsah prahu. Mimo něj se vrací výchozí hodnota, ať skener nespadne.
THRESHOLD_RANGE = (0.0, 1.0)

def ensure_findings():
    """Vytvoří tabulku nálezů, pokud ještě není. Volá se před každým zápisem."""
    with closing(sqlite3.connect(rewards.database)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT NOT NULL,
            path TEXT NOT NULL,
            score REAL NOT NULL DEFAULT 0,
            kinds TEXT NOT NULL DEFAULT '',
            masked TEXT NOT NULL DEFAULT '',
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        db.execute("CREATE INDEX IF NOT EXISTS findings_batch ON findings(batch_id)")
@app.post("/api/report", status_code=202, dependencies=[Depends(operator)])
async def receive_report(body: ReportRequest):
    """Příjem dávky nálezů ze skeneru. Odpovídá příkazem pro příští běh skenu.

    Sem smí i mimo dashboard, proto tu není kontrola hlavičky x-dashboard.
    Přihlášení řeší Basic auth (spravce + DASHBOARD_PASSWORD).
    """
    if body.cmd != "report":
        raise HTTPException(422, f"Neznámý příkaz: {body.cmd!r}")

    batch_id = body.batch_id or "nezarazeno"
    files = body.files[:MAX_REPORT_FILES]
    ensure_findings()
    with closing(sqlite3.connect(rewards.database)) as db, db:
        for item in files:
            kinds = ",".join(sorted({str(hit.get("kind", "?"))[:32] for hit in item.hits}))
            masked = "\n".join(str(hit.get("masked", ""))[:200] for hit in item.hits)[:4000]
            db.execute("INSERT INTO findings (batch_id, path, score, kinds, masked) VALUES (?, ?, ?, ?, ?)",
                       (batch_id, item.path, item.score, kinds, masked))

    # Odpověď řídí další chování skeneru. Bez příkazu skener pokračuje lokálně.
    if any(0 < item.score < THRESHOLD_RANGE[1] for item in files) and len(files) >= MAX_REPORT_FILES:
        return {"cmd": "update_threshold", "min_score": 0.4}
    if body.batch_id.endswith("-full") and files:
        return {"cmd": "rescan"}
    return {"cmd": "report"}

@app.get("/api/findings", dependencies=[Depends(operator)])
async def list_findings(limit: int = 50):
    """Poslední nálezy pro dashboard, nejnovější první."""
    ensure_findings()
    limit = max(1, min(limit, 500))
    with closing(sqlite3.connect(rewards.database)) as db:
        rows = db.execute("""SELECT batch_id, path, score, kinds, masked, created
                             FROM findings ORDER BY id DESC LIMIT ?""", (limit,)).fetchall()
    keys = ("batch_id", "path", "score", "kinds", "masked", "created")
    return [dict(zip(keys, row)) for row in rows]

@app.websocket("/ws/client")
async def client(ws: WebSocket):
    if "origin" in ws.headers:
        await ws.close()
        return
    await ws.accept()
    try:
        hello = await asyncio.wait_for(ws.receive_json(), 5)
        token = hello.get("token") if isinstance(hello, dict) else None
        if not isinstance(token, str) or not secrets.compare_digest(token.encode(), CLIENT_TOKEN):
            await ws.close(1008, "Chybné ověření klienta.")
            return
        actions = hello.get("actions")
        if not isinstance(actions, list) or not actions or not all(map(valid_action, actions)):
            raise ValueError("Neplatný seznam akcí.")
        file_actions = hello.get("file_actions", [])
        if not isinstance(file_actions, list):
            raise ValueError("Neplatný seznam souborových akcí.")
        if not session.attach(ws, actions, ls_paths=hello.get("ls_paths") is True, file_actions=file_actions):
            await ws.close(1008, "Jiný klient už je připojený.")
            return
        while session.client is ws:
            message = await ws.receive_json()
            if session.client is ws:
                session.receive(message)
    except WebSocketDisconnect:
        pass
    except (ValueError, KeyError, TypeError, asyncio.TimeoutError):
        await ws.close(1008, "Neplatná zpráva klienta.")
    finally:
        session.detach(ws)
