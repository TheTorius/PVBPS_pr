"""Stav jednoho připojeného počítače a průběžný výstup poslední akce."""

import asyncio
import json
import shlex
from collections import deque


CHUNK_SIZE = 2048
FILE_ACTIONS = ("cat", "grep")


def valid_action(name):
    return isinstance(name, str) and bool(name) and "/" not in name and all(
        ord(char) >= 32 and ord(char) != 127 and not 0xD800 <= ord(char) <= 0xDFFF
        for char in name
    )

SCANNER_FLAGS = {"--max-files": int, "--min-score": float}
SCANNER_MAX_ARGS = 6


def valid_scanner_arguments(arguments):
    """Povolí skeneru jen dvojice přepínač a kladné číslo.

    Args:
        arguments: Seznam argumentů z dashboardu.

    Returns:
        ``True``, když jde o sudý počet dvojic ze známých přepínačů s číslem.
    """
    if not isinstance(arguments, list) or not arguments or len(arguments) > SCANNER_MAX_ARGS:
        return False
    for index in range(0, len(arguments), 2):
        flag = arguments[index]
        if flag not in SCANNER_FLAGS or index + 1 >= len(arguments):
            return False
        try:
            value = SCANNER_FLAGS[flag](arguments[index + 1])
        except ValueError:
            return False
        if value < 0:
            return False
    return not len(arguments) % 2

def valid_arguments(action, arguments):
    return isinstance(arguments, list) and (
        not arguments or (
            action == "ls" and len(arguments) <= 3 and all(
                isinstance(flag, str) and 2 <= len(flag) <= 4
                and flag.startswith("-") and all(option in "lah" for option in flag[1:])
                for flag in arguments
            )
        ) or (action == "scanner" and valid_scanner_arguments(arguments))
    )

def valid_operand(value):
    return isinstance(value, str) and 0 < len(value) <= 4096 and all(
        ord(char) >= 32 and ord(char) != 127 and not 0xD800 <= ord(char) <= 0xDFFF
        for char in value
    )


def valid_file_arguments(action, arguments):
    if not isinstance(arguments, list):
        return False
    if action == "cat":
        return not arguments
    return action == "grep" and (
        len(arguments) == 1 or (len(arguments) == 2 and arguments[0] == "-n")
    ) and valid_operand(arguments[-1])


class Session:
    def __init__(self):
        self.client = None
        self.actions = []
        self.ls_paths = False
        self.file_actions = ()
        self.run_id = 0
        self.action = None
        self.phase = "idle"
        self.exit_code = None
        self.output = deque(maxlen=128)
        self.chunk_count = 0
        self.changed = asyncio.Event()

    def notify(self):
        self.changed.set()
        self.changed = asyncio.Event()

    def attach(self, client, actions, ls_paths=False, file_actions=()):
        if self.client is not None:
            return False
        self.client = client
        self.actions = sorted(set(actions))
        self.ls_paths = ls_paths
        self.file_actions = tuple(action for action in FILE_ACTIONS if action in actions and action in file_actions)
        self.notify()
        return True

    def detach(self, client):
        if self.client is client:
            self.client = None
            self.actions = []
            self.ls_paths = False
            self.file_actions = ()
            if self.phase == "running":
                self.phase = "disconnected"
            self.notify()

    async def start(self, action):
        client = self.client
        if client is None:
            raise RuntimeError("Vzdálený klient je odpojený.")
        if self.phase == "running":
            raise RuntimeError("Počkej na dokončení spuštěné akce.")
        entered = action
        arguments = []
        directory = None
        file = None
        if action not in self.actions:
            command, *_ = action.split(maxsplit=1) or [""]
            if command == "ls":
                action, *arguments = shlex.split(action)
                if arguments and not arguments[-1].startswith("-"):
                    directory = arguments.pop()
            elif command in FILE_ACTIONS:
                action, *arguments = shlex.split(action)
                if arguments:
                    file = arguments.pop()
        if action not in self.actions:
            raise ValueError("Klient tuto akci nepovoluje.")
        if file is not None or action in self.file_actions:
            if action not in self.file_actions:
                raise ValueError("Čtení souborů vyžaduje aktuálního klienta spuštěného s --ls-root.")
            if not valid_operand(file) or not valid_file_arguments(action, arguments):
                raise ValueError('Použij cat SOUBOR nebo grep [-n] "hledaný text" SOUBOR.')
        elif not valid_arguments(action, arguments) or (directory is not None and not valid_operand(directory)):
            raise ValueError('Použij ls, přepínače -l, -a nebo -h a nejvýše jednu cestu, například ls -la "nové kolo".')
        if directory is not None and not self.ls_paths:
            raise ValueError("Výpis zadané cesty vyžaduje aktuálního klienta spuštěného s --ls-root.")

        self.run_id += 1
        self.action = entered
        self.phase = "running"
        self.exit_code = None
        self.output.clear()
        self.chunk_count = 0
        self.notify()
        try:
            message = {"type": "run", "id": self.run_id, "action": action}
            if arguments:
                message["arguments"] = arguments
            if directory is not None:
                message["directory"] = directory
            if file is not None:
                message["file"] = file
            await client.send_json(message)
        except Exception as error:
            # Různé ASGI servery hlásí ztrátu spojení různými výjimkami.
            self.detach(client)
            raise RuntimeError("Spojení s klientem se přerušilo.") from error

    def receive(self, message):
        if not isinstance(message, dict) or self.phase != "running" or message.get("id") != self.run_id:
            raise ValueError("Neočekávaná zpráva.")
        if message.get("type") == "output":
            stream = message.get("stream")
            text = message.get("text")
            if stream not in ("stdout", "stderr") or not isinstance(text, str) or len(text) > CHUNK_SIZE:
                raise ValueError("Neplatný výstup.")
            self.output.append([stream, text])
            self.chunk_count += 1
        elif message.get("type") == "exit" and type(message.get("code")) is int:
            self.exit_code = message["code"]
            self.phase = "finished"
        else:
            raise ValueError("Neplatný typ zprávy.")
        self.notify()

    async def events(self):
        previous_run = None
        cursor = 0
        while True:
            changed = self.changed
            first_chunk = self.chunk_count - len(self.output)
            reset = previous_run != self.run_id or cursor < first_chunk
            packet = {
                "online": self.client is not None, "actions": self.actions,
                "action": self.action, "phase": self.phase, "code": self.exit_code,
                "reset": reset, "truncated": reset and first_chunk > 0,
                "output": list(self.output)[0 if reset else cursor - first_chunk:],
            }
            previous_run = self.run_id
            cursor = self.chunk_count
            yield f"data: {json.dumps(packet, ensure_ascii=False)}\n\n"
            while not changed.is_set():
                try:
                    await asyncio.wait_for(changed.wait(), 15)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
