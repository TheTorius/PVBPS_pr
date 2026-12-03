import asyncio
import json
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, WebSocket, WebSocketDisconnect


class Rewards:
    def __init__(self, configuration, database: Path, reserved_tokens):
        players = json.loads(configuration)
        if not isinstance(players, dict) or not all(
            isinstance(name, str) and 0 < len(name) <= 80 and name == name.strip()
            and isinstance(token, str) and token.strip()
            for name, token in players.items()
        ):
            raise ValueError("REWARD_TOKENS musí být objekt se jmény hráčů a jejich tokeny.")
        self.tokens = {name: token.encode() for name, token in players.items()}
        distinct = set(self.tokens.values())
        if len(distinct) != len(players) or distinct.intersection(reserved_tokens):
            raise ValueError("Každý hráč potřebuje vlastní token odlišný od přihlášení do dashboardu i klienta.")
        self.online = {}
        self.database = database
        if players:
            with closing(sqlite3.connect(database)) as db, db:
                db.execute("""CREATE TABLE IF NOT EXISTS rewards (
                    id TEXT PRIMARY KEY, player TEXT NOT NULL, text TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('pending', 'saved', 'failed'))
                )""")
                db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_pending_reward
                              ON rewards(player) WHERE status = 'pending'""")

    def latest(self, player):
        with closing(sqlite3.connect(self.database)) as db:
            row = db.execute("SELECT id, text, status FROM rewards WHERE player = ? ORDER BY rowid DESC LIMIT 1",
                             (player,)).fetchone()
        return dict(zip(("id", "text", "status"), row)) if row else None

    def players(self):
        return [{"name": name, "online": name in self.online, "reward": self.latest(name)} for name in self.tokens]

    async def deliver(self, ws, reward):
        try:
            await ws.send_json({"type": "reward", "id": reward["id"], "text": reward["text"]})
        except (WebSocketDisconnect, OSError, RuntimeError):
            # Nevyřízená odměna zůstane v databázi pro příští připojení hry.
            pass

    async def assign(self, player, text):
        if player not in self.tokens:
            raise HTTPException(404, "Neznámý hráč.")
        text = text.strip()
        if not 1 <= len(text) <= 2000 or "\0" in text:
            raise HTTPException(422, "Zadej text odměny v rozsahu 1 až 2000 znaků.")
        reward = {"id": str(uuid4()), "text": text, "status": "pending"}
        try:
            with closing(sqlite3.connect(self.database)) as db, db:
                db.execute("INSERT INTO rewards (id, player, text, status) VALUES (?, ?, ?, 'pending')",
                           (reward["id"], player, text))
        except sqlite3.IntegrityError as error:
            raise HTTPException(409, "Hra ještě nepotvrdila předchozí odměnu.") from error
        if player in self.online:
            await self.deliver(self.online[player], reward)
        return reward

    async def connect(self, ws: WebSocket):
        await ws.accept()
        player = None
        try:
            hello = await asyncio.wait_for(ws.receive_json(), 5)
            token = hello.get("token") if isinstance(hello, dict) else None
            if isinstance(token, str):
                player = next((name for name, key in self.tokens.items()
                               if secrets.compare_digest(key, token.encode())), None)
            if player is None or player in self.online:
                await ws.close(1008, "Neplatný token nebo již připojená hra.")
                return
            self.online[player] = ws
            reward = self.latest(player)
            if reward and reward["status"] == "pending":
                await self.deliver(ws, reward)
            while True:
                reply = await ws.receive_json()
                if not isinstance(reply, dict) or reply.get("type") not in ("saved", "failed") or not isinstance(reply.get("id"), str):
                    raise ValueError("Neplatné potvrzení.")
                with closing(sqlite3.connect(self.database)) as db, db:
                    changed = db.execute("""UPDATE rewards SET status = ?
                        WHERE player = ? AND id = ? AND status = 'pending'""", (reply["type"], player, reply["id"]))
                    if changed.rowcount != 1:
                        raise ValueError("Neznámá odměna.")
        except WebSocketDisconnect:
            pass
        except (ValueError, TypeError, KeyError, TimeoutError):
            await ws.close(1008, "Neplatná zpráva hry.")
        finally:
            if self.online.get(player) is ws:
                del self.online[player]
