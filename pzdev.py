#!/usr/bin/env python3
"""pzdev — hot-reload Lua for a Project Zomboid mod under development.

Saves a .lua in the repo, the file is copied into the game's mod folder and the
running game re-runs it through the PZDevBridge mod. No game restart.

Usage:
    python pzdev.py install                      # copy the bridge mod, enable it
    python pzdev.py watch [--src DIR] [--mod-id ID]
    python pzdev.py once <file.lua> [--src DIR] [--mod-id ID]
    python pzdev.py doctor                       # show the last bridge self-test
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HOME = Path(os.path.expanduser("~"))
ZOMBOID = HOME / "Zomboid"
MODS = ZOMBOID / "mods"
BRIDGE_ID = "PZDevBridge"
BRIDGE_DST = MODS / BRIDGE_ID
HERE = Path(__file__).resolve().parent
BRIDGE_SRC = HERE / "bridge"

DEFAULT_SRC = Path(r"C:\Users\vital\code-win\pz-mods\KnoxDocuments")
DEFAULT_MOD_ID = "KnoxDocuments"

LUA_SUFFIXES = {".lua"}
WATCH_IGNORE = {".git", "tools", "docs", "__pycache__", ".venv", "dist"}

# The bridge resolves these relative to <Zomboid>/Lua (that is where getFileWriter lands),
# with the mod-folder copies as a fallback.
CMD_CANDIDATES = [
    ZOMBOID / "Lua" / "pzdev" / "cmd.txt",
    ZOMBOID / "pzdev" / "cmd.txt",
    BRIDGE_DST / "common" / "media" / "pzdev.cmd",
    BRIDGE_DST / "42" / "media" / "pzdev.cmd",
]
OUT_CANDIDATES = [
    ZOMBOID / "Lua" / "pzdev" / "out.txt",
    ZOMBOID / "pzdev" / "out.txt",
    BRIDGE_DST / "common" / "media" / "pzdev.out",
]


def die(msg: str) -> "NoReturn":
    print(f"[pzdev] {msg}", file=sys.stderr)
    raise SystemExit(1)


def say(msg: str) -> None:
    print(f"[pzdev] {msg}", flush=True)


def process_running(image: str) -> bool:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {image}", "/NH"],
            capture_output=True, text=True, encoding="cp866", errors="replace", timeout=10,
        ).stdout or ""
    except Exception:
        return False
    return image.lower().split(".")[0] in out.lower()


def game_running() -> bool:
    return process_running("ProjectZomboid64.exe") or process_running("java.exe")


def media_path(rel: str) -> str:
    """common/media/x.lua and 42/media/x.lua both load as media/x.lua in the engine."""
    parts = rel.replace("\\", "/").split("/")
    if len(parts) > 1 and (parts[0] == "common" or parts[0][:1].isdigit()):
        return "/".join(parts[1:])
    return "/".join(parts)


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05)
    tmp.replace(path)


def write_command(seq: str, mod_id: str, rels: list[str]) -> None:
    body = f"seq={seq}\nmod={mod_id}\nfiles={'|'.join(rels)}\n"
    for path in CMD_CANDIDATES:
        atomic_write(path, body)


def read_reply(seq: str, timeout: float = 8.0) -> tuple[bool, str]:
    """Wait for the bridge's reply file to carry our seq."""
    deadline = time.time() + timeout
    best = None
    while time.time() < deadline:
        for path in OUT_CANDIDATES:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if f"seq={seq}" in text:
                return True, text
            if text and (best is None or len(text) > len(best)):
                best = text
        time.sleep(0.2)
    return False, best or ""


def copy_to_game(src_root: Path, rel: Path, mod_id: str) -> None:
    dst = MODS / mod_id / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_root / rel, dst)


def reload(rels: list[str], mod_id: str, quiet: bool = False) -> bool:
    seq = str(int(time.time() * 1000))
    write_command(seq, mod_id, rels)
    ok, text = read_reply(seq)
    if not ok:
        if not game_running():
            say("игра не запущена — файлы синхронизированы, перезагрузку отправить некому")
        else:
            say("мост не ответил за 8 с: мод PZDevBridge не включён в этом сейве?")
        if text:
            say("последний ответ: " + text.replace("\n", " | ")[:400])
        return False
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not quiet:
        for ln in lines[1:]:
            print("   " + ln)
    failed = 0
    for ln in lines:
        if ln.startswith("failed="):
            failed = int(ln.split("=", 1)[1] or 0)
    return failed == 0


def install(_: argparse.Namespace) -> None:
    if not BRIDGE_SRC.exists():
        die(f"нет исходников моста: {BRIDGE_SRC}")
    MODS.mkdir(parents=True, exist_ok=True)
    shutil.copytree(BRIDGE_SRC, BRIDGE_DST, dirs_exist_ok=True)
    for path in CMD_CANDIDATES:
        if not path.exists():
            atomic_write(path, "seq=0\nmod=\nfiles=\n")
    # Enable the bridge in the default mod list used for new games.
    default = MODS / "default.txt"
    if default.exists():
        text = default.read_text(encoding="utf-8-sig", errors="replace")
        if BRIDGE_ID not in text:
            if "mods" in text:
                text = text.replace("mods\n{", f"mods\n{{\n    mod = {BRIDGE_ID},", 1)
            else:
                text += f"\nmods\n{{\n    mod = {BRIDGE_ID},\n}}\n"
            default.write_text(text, encoding="utf-8-sig")
            say(f"добавил {BRIDGE_ID} в {default}")
    say(f"мост установлен: {BRIDGE_DST}")
    say("включи PZDevBridge в списке модов сейва (Mods → PZ Dev Bridge) и запусти игру с -debug")


def iter_lua(root: Path, target: str | None) -> list[Path]:
    files = []
    for path in root.rglob("*.lua"):
        rel = path.relative_to(root)
        if any(part in WATCH_IGNORE for part in rel.parts):
            continue
        if target and target.replace("\\", "/") not in str(rel).replace("\\", "/"):
            continue
        files.append(rel)
    return sorted(files)


def watch(args: argparse.Namespace) -> None:
    src = Path(args.src).resolve()
    if not src.exists():
        die(f"нет исходников: {src}")
    files = iter_lua(src, args.filter)
    state = {rel: (src / rel).stat().st_mtime_ns for rel in files}
    say(f"слежу за {len(files)} .lua в {src}")
    say(f"мод {args.mod_id}, приёмник {MODS / args.mod_id}")
    if not game_running():
        say("ВНИМАНИЕ: игра сейчас не запущена — правки будут только копироваться")
    pending: list[Path] = []
    last_change = 0.0
    while True:
        changed = False
        for rel in files:
            path = src / rel
            try:
                mtime = path.stat().st_mtime_ns
            except OSError:
                continue
            if state.get(rel) != mtime:
                state[rel] = mtime
                if rel not in pending:
                    pending.append(rel)
                changed = True
        if changed:
            last_change = time.time()
        if pending and time.time() - last_change > args.debounce:
            rels = list(pending)
            pending.clear()
            for rel in rels:
                copy_to_game(src, rel, args.mod_id)
            say("изменено: " + ", ".join(str(r) for r in rels))
            reload([media_path(str(r)) for r in rels], args.mod_id)
        time.sleep(0.25)


def once(args: argparse.Namespace) -> None:
    src = Path(args.src).resolve()
    mod_root = MODS / args.mod_id
    rels: list[Path] = []
    for raw in args.files:
        path = Path(raw)
        path = path if path.is_absolute() else (src / raw)
        path = path.resolve()
        if not path.exists():
            die(f"нет файла: {path}")
        try:
            rel = path.relative_to(src)
        except ValueError:
            die(f"файл вне исходников {src}: {path}")
        if not mod_root.exists():
            die(f"нет папки мода в игре: {mod_root}")
        copy_to_game(src, rel, args.mod_id)
        rels.append(rel)
    ok = reload([media_path(str(r)) for r in rels], args.mod_id)
    raise SystemExit(0 if ok else 2)


def doctor(_: argparse.Namespace) -> None:
    console = ZOMBOID / "console.txt"
    if not console.exists():
        die(f"нет {console}")
    lines = console.read_text(encoding="utf-8", errors="replace").splitlines()
    marks = [i for i, ln in enumerate(lines) if "[PZDev] === self-test" in ln]
    if not marks:
        say("в console.txt нет self-test: мод PZDevBridge не загружался в этом запуске")
        return
    start = marks[-1]
    for ln in lines[start:start + 40]:
        print(ln)
        if "self-test end" in ln:
            break


def main() -> None:
    ap = argparse.ArgumentParser(prog="pzdev", description="PZ hot-reload helper")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("install", help="copy the bridge mod into Zomboid/mods")
    p.set_defaults(func=install)

    p = sub.add_parser("watch", help="watch repo .lua and reload them in game")
    p.add_argument("--src", default=str(DEFAULT_SRC))
    p.add_argument("--mod-id", default=DEFAULT_MOD_ID)
    p.add_argument("--filter", default=None, help="only paths containing this substring")
    p.add_argument("--debounce", type=float, default=0.35)
    p.set_defaults(func=watch)

    p = sub.add_parser("once", help="reload one or more files now")
    p.add_argument("files", nargs="+")
    p.add_argument("--src", default=str(DEFAULT_SRC))
    p.add_argument("--mod-id", default=DEFAULT_MOD_ID)
    p.set_defaults(func=once)

    p = sub.add_parser("doctor", help="print the last bridge self-test from console.txt")
    p.set_defaults(func=doctor)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
