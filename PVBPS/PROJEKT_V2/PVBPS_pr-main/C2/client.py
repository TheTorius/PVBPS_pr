import argparse
import asyncio
import codecs
import json
import os
import signal
import stat
import sys
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from websockets import connect
from websockets.exceptions import ConnectionClosed, WebSocketException

from session import CHUNK_SIZE, FILE_ACTIONS, valid_action, valid_arguments, valid_file_arguments, valid_operand


ROOT = Path(__file__).resolve().parent
SCRIPTS = ROOT / "scripts"


@contextmanager
def open_ls_directory(directory, roots):
    if not roots:
        raise ValueError("Pro přístup k zadané cestě nastav na klientovi --ls-root.")

    path = Path(directory)
    if not path.is_absolute():
        path = roots[0] / path
    root = min((root for root in roots if path.is_relative_to(root)),
               key=lambda root: len(root.parts), default=None)
    if root is None:
        raise ValueError("Cesta je mimo povolené kořeny.")

    flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptors = [os.open(root, flags)]
    try:
        for component in path.relative_to(root).parts:
#            if component == "..":
#                if len(descriptors) == 1:
#                    raise ValueError("Cesta je mimo povolené kořeny.")
#                os.close(descriptors.pop())
#            else:
                descriptors.append(os.open(component, flags, dir_fd=descriptors[-1]))
        yield descriptors[-1]
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


@contextmanager
def open_input_file(file, roots):
    path = Path(file)
    if not path.name or path.name == ".." or file.endswith("/"):
        raise ValueError("Zadej cestu k běžnému souboru.")
    with open_ls_directory(path.parent, roots) as parent:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        descriptor = os.open(path.name, flags, dir_fd=parent)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise ValueError("Zadej cestu k běžnému souboru.")
            yield descriptor
        finally:
            os.close(descriptor)


async def execute(ws, run_id, action, actions, arguments, directory=None, roots=(), file=None):
    async def send(kind, **fields):
        await ws.send(json.dumps({"type": kind, "id": run_id, **fields}, ensure_ascii=False))

    if action not in actions:
        await send("output", stream="stderr", text="Tato akce není na klientovi povolená.\n")
        await send("exit", code=64)
        return

    filename = actions[action]
    if file is not None or (action in FILE_ACTIONS and filename == action):
        if (filename != action or directory is not None or not valid_operand(file)
                or not valid_file_arguments(action, arguments)):
            await send("output", stream="stderr", text='Použij cat SOUBOR nebo grep [-n] "hledaný text" SOUBOR.\n')
            await send("exit", code=64)
            return
    elif not valid_arguments(action, arguments) or (arguments and filename != "ls"):
        await send("output", stream="stderr", text="Přepínače -l, -a a -h patří k ls, --max-files a --min-score ke scanneru.\n")
        await send("exit", code=64)
        return
    if directory is not None and (action != "ls" or filename != "ls" or not valid_operand(directory)):
        await send("output", stream="stderr", text="Cestu lze zadat pouze pro program scripts/ls.\n")
        await send("exit", code=64)
        return

    env = {key: value for key, value in os.environ.items()
           if key not in ("CLIENT_TOKEN", "DASHBOARD_PASSWORD", "REWARD_TOKENS")}
    env["SSH_ORIGINAL_COMMAND"] = action
    options = dict(env=env, start_new_session=True,
                   stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        if file is not None:
            program_args = ("-F", *arguments[:-1], "-e", arguments[-1]) if action == "grep" else ()
            with open_input_file(file, roots) as descriptor:
                proc = await asyncio.create_subprocess_exec(SCRIPTS / filename, *program_args, stdin=descriptor, **options)
        elif directory is None:
            proc = await asyncio.create_subprocess_exec(
                ROOT / "server", SCRIPTS, filename, *arguments, stdin=asyncio.subprocess.DEVNULL, **options,
            )
        else:
            with open_ls_directory(directory, roots) as descriptor:
                proc = await asyncio.create_subprocess_exec(
                    SCRIPTS / filename, *arguments, cwd=f"/proc/self/fd/{descriptor}",
                    stdin=asyncio.subprocess.DEVNULL, pass_fds=(descriptor,), **options,
                )
    except ValueError as error:
        await send("output", stream="stderr", text=f"{error}\n")
        await send("exit", code=64)
        return
    except OSError as error:
        if file is not None:
            text = "Soubor nelze otevřít nebo přečíst."
        elif directory is not None:
            text = "Adresář nelze otevřít nebo vypsat."
        else:
            text = f"Nelze spustit server: {error}"
        await send("output", stream="stderr", text=f"{text}\n")
        await send("exit", code=126)
        return

    async def forward(pipe, stream):
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        while True:
            data = await pipe.read(CHUNK_SIZE - 1)
            text = decoder.decode(data, final=not data)
            if text:
                await send("output", stream=stream, text=text)
            if not data:
                return

    try:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(forward(proc.stdout, "stdout"))
            tasks.create_task(forward(proc.stderr, "stderr"))
        code = await proc.wait()
    except BaseException:
        # Ukonči při ztrátě relace také potomky skriptu a dočti jeho roury.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await proc.communicate()
        raise
    await send("exit", code=code if code >= 0 else 128 - code)


async def listen(url, token, actions, roots):
    async with connect(url, max_size=32768) as ws:
        await ws.send(json.dumps({
            "token": token, "actions": sorted(actions),
            "ls_paths": bool(roots) and actions.get("ls") == "ls",
            "file_actions": [action for action in FILE_ACTIONS if roots and actions.get(action) == action],
        }))
        closed = asyncio.create_task(ws.wait_closed())
        try:
            async for raw in ws:
                msg = json.loads(raw)
                if not isinstance(msg, dict) or msg.get("type") != "run" or type(msg.get("id")) is not int or not isinstance(msg.get("action"), str):
                    raise ValueError("Dashboard poslal neplatnou akci.")
                job = asyncio.create_task(execute(
                    ws, msg["id"], msg["action"], actions, msg.get("arguments", []),
                    msg.get("directory"), roots,
                    file=msg.get("file"),
                ))
                try:
                    await asyncio.wait((job, closed), return_when=asyncio.FIRST_COMPLETED)
                finally:
                    if not job.done():
                        job.cancel()
                    await asyncio.gather(job, return_exceptions=True)
                if job.cancelled():
                    break
                job.result()
        finally:
            closed.cancel()
            await asyncio.gather(closed, return_exceptions=True)


def executable(path):
    return path.is_file() and os.access(path, os.X_OK)


def discover_actions():
    actions = {}
    for path in SCRIPTS.iterdir():
        name = path.name.removesuffix(".sh")
        if not valid_action(name) or path.is_symlink() or not executable(path):
            continue
        if path.name.endswith(".sh"):
            actions[name] = path.name
        else:
            try:
                with path.open("rb") as script:
                    if script.read(2) == b"#!":
                        actions.setdefault(name, path.name)
            except OSError:
                continue
    for name in ("ls", *FILE_ACTIONS):
        program = SCRIPTS / name
        if not program.is_symlink() and executable(program):
            actions[name] = name
    return actions


def main():
    parser = argparse.ArgumentParser(description="Připojí pojmenované lokální skripty k dashboardu.")
    parser.add_argument("url", help="WebSocket URL dashboardu s cestou /ws/client")
    parser.add_argument("--allow", action="append", metavar="AKCE", help="Povolí konkrétní spustitelný soubor (výchozí: kontrola).")
    parser.add_argument("--all-scripts", action="store_true", help="Načte spustitelné skripty ze složky scripts i bez přípony.")
    parser.add_argument("--ls-root", action="append", type=Path, default=[], metavar="ADRESÁŘ",
                        help="Povolený kořen pro ls, cat a grep. Lze uvést vícekrát.")
    args = parser.parse_args()
    url = urlsplit(args.url)
    if url.scheme != "wss" and not (url.scheme == "ws" and url.hostname in ("localhost", "127.0.0.1", "::1")):
        parser.error("Použij wss:// nebo ws:// na místní adrese přes SSH tunel.")
    token = os.environ.get("CLIENT_TOKEN")
    if not token:
        parser.error("Nastav CLIENT_TOKEN stejně jako na dashboardu.")
    if not os.access(ROOT / "server", os.X_OK):
        parser.error("Ve složce projektu nejdřív sestav C++ program server.")
    if not SCRIPTS.is_dir():
        parser.error("Ve složce projektu chybí adresář scripts.")
    actions = discover_actions() if args.all_scripts else {}
    for action in args.allow or ([] if args.all_scripts else ["kontrola"]):
        if not valid_action(action):
            parser.error(f"Neplatný název akce: {action!r}")
        for name in (f"{action}.sh", action):
            if executable(SCRIPTS / name):
                actions[action] = name
                break
        else:
            parser.error(f"Chybí spustitelný soubor pro akci: {action}")
    if not actions:
        parser.error("Ve složce scripts nejsou žádné spustitelné skripty.")
    roots = []
    for path in args.ls_root:
        try:
            root = path.resolve(strict=True)
        except (OSError, RuntimeError):
            parser.error(f"Kořen ls nelze najít: {path}")
        if root == Path("/") or not root.is_dir():
            parser.error(f"Kořen ls musí být existující adresář uvnitř souborového systému: {path}")
        roots.append(root)
    try:
        asyncio.run(listen(args.url, token, actions, roots))
    except KeyboardInterrupt:
        pass
    except (OSError, WebSocketException, ValueError, ExceptionGroup) as error:
        sys.exit(f"Spojení s dashboardem skončilo: {error}")


if __name__ == "__main__":
    main()
