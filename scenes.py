"""Opt-in foreground metadata. Never feed names or URLs to the predictor."""

import base64
import hashlib
import re
import sqlite3
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from foreground import app_path, foreground
from spaces import Route

APPS = {
    "chrome.exe": "chrome",
    "qq.exe": "qq",
    "chatgpt.exe": "codex",
    "codex.exe": "codex",
}
LABELS = {"chrome": "Chrome", "qq": "QQ", "codex": "Codex"}
DEFAULTS = {"chrome": "网页", "qq": "QQ 会话", "codex": "智能助手"}
READER = Path(__file__).resolve().parent / "native/bin/x64/SceneReader.exe"


@dataclass(frozen=True)
class Scene:
    kind: str
    key: str
    caption: str


def identify(kind, raw):
    raw = " ".join(raw.split())
    if not raw or len(raw) > 4096 or not raw.isprintable():
        return None
    if kind == "chrome":
        try:
            u = urlsplit(raw if "://" in raw else "https://" + raw)
            domain = (u.hostname or "").lower().rstrip(".")
            if (
                u.scheme not in ("http", "https")
                or u.username is not None
                or u.port == 0
                or "." not in domain
                or not re.fullmatch(r"[\w.-]+", domain)
            ):
                return None
        except ValueError:
            return None
        raw = domain
        if domain in (
            "chatgpt.com",
            "chat.openai.com",
            "claude.ai",
            "gemini.google.com",
        ):
            m = re.search(r"/(?:c|chat|app)/([a-zA-Z0-9_-]{6,128})(?:/|$)", u.path)
            if m:
                raw += "/" + m[1]
        caption = domain[:16]
    elif kind == "qq":
        if raw.lower() in {
            "qq",
            "腾讯qq",
            "消息",
            "联系人",
            "群聊",
            "qq聊天",
            "qq nt",
            "qqnt",
        }:
            return None
        caption = "QQ " + raw[:12]
    elif kind == "codex":
        if raw.lower() in {
            "新对话",
            "新聊天",
            "新会话",
            "new chat",
            "new thread",
            "codex",
            "chatgpt",
            "share",
            "分享",
        }:
            return None
        caption = "Codex"
    else:
        return None
    key = hashlib.sha256((kind + "\0" + raw).encode("utf8")).hexdigest()
    return Scene(kind, key, caption + " · " + key[:5])


class Links:
    def __init__(self, book):
        self.book = book
        self.db = book.db

    def rows(self):
        return self.db.execute("""SELECT key,kind,caption,l.project,coalesce(p.name,'项目通用') FROM echo_links l
         LEFT JOIN echo_people p ON p.space=l.space AND p.project=l.project ORDER BY l.rowid DESC""").fetchall()

    @staticmethod
    def matches(db, key, route):
        # Another window may have paused, removed or restored this link.
        try:
            return bool(
                db.execute(
                    """SELECT 1 FROM echo_links l WHERE key=? AND project=? AND space=?
                AND NOT EXISTS (SELECT 1 FROM echo_paused_links WHERE key=l.key)""",
                    (key, route.project, route.space),
                ).fetchone()
            )
        except sqlite3.Error:
            return False

    def paused(self, key):
        return (
            self.db.execute(
                "SELECT 1 FROM echo_paused_links WHERE key=?", (key,)
            ).fetchone()
            is not None
        )

    def pause(self, key, enabled):
        with self.db:
            if enabled:
                self.db.execute(
                    "INSERT OR IGNORE INTO echo_paused_links SELECT key FROM echo_links WHERE key=?",
                    (key,),
                )
                if not self.paused(key):
                    raise ValueError("会话已移除")
            else:
                if self.needs_binding(key):
                    raise ValueError("恢复备份后，请先将该会话绑定到项目或对象")
                self.db.execute("DELETE FROM echo_paused_links WHERE key=?", (key,))

    def needs_binding(self, key):
        return bool(
            self.db.execute(
                "SELECT 1 FROM echo_links WHERE key=? AND project=''", (key,)
            ).fetchone()
        )

    def bind(self, key, route):
        if route.project not in self.book.projects() or (
            route.space and route.space not in self.book.people(route.project).values()
        ):
            raise ValueError("请选择有效的项目和对象")
        with self.db:
            if not self.db.execute(
                "UPDATE echo_links SET project=?,space=? WHERE key=?",
                (route.project, route.space, key),
            ).rowcount:
                raise ValueError("会话已移除")

    def unlink(self, key):
        with self.db:
            self.db.execute("DELETE FROM echo_links WHERE key=?", (key,))

    def resolve(self, scene, app):
        if self.paused(scene.key):
            raise ValueError("该会话仅用基础拼音")
        row = self.db.execute(
            "SELECT project,space FROM echo_links WHERE key=?", (scene.key,)
        ).fetchone()
        if row and (not row[1] or row[1] in self.book.people(row[0]).values()):
            return Route(*row)
        project = next(iter(self.book.mem.lib.resolve(app=app)), DEFAULTS[scene.kind])
        name = scene.caption
        people = self.book.people(project)
        i = 1
        while name in people:
            i += 1
            name = scene.caption[:16] + " · " + str(i)
        space = self.book.add(project, name)
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO echo_links VALUES(?,?,?,?,?)",
                (scene.key, scene.kind, scene.caption, project, space),
            )
        return Route(project, space)


@dataclass(frozen=True)
class Active:
    app: str
    hwnd: int
    scene: Scene
    route: Route
    stamp: float


def choose(
    manual, selected, active, app, library, clock=time.monotonic, window=foreground
):
    kind = APPS.get(app.lower())
    if kind not in selected:
        return manual.resolve(library, app), True
    if (
        active
        and active.app == app.lower()
        and clock() - active.stamp < 1.35
        and active.hwnd == window()
    ):
        return active.route, True
    # Unknown foreground: do not borrow the previous object's vocabulary or learn.
    return Route("试用").resolve(library, app), False


class Observer:
    def __init__(self, policy):
        self.policy = policy
        self.allowed = frozenset()
        self.stop = threading.Event()
        self.sample = None
        self.proc = None
        self.started = 0
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def read(self, h, kind):
        if not self.proc or self.proc.poll() is not None:
            self.proc = subprocess.Popen(
                [str(READER)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        p = self.proc
        self.started = time.monotonic()
        try:
            p.stdin.write(f"{h} {kind}\n".encode("ascii"))
            p.stdin.flush()
            return base64.b64decode(p.stdout.readline()).decode("utf8")
        finally:
            self.started = 0

    def watch(self):
        if self.started and time.monotonic() - self.started > 2:
            self.kill()

    def kill(self):
        p = self.proc
        if p and p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass

    def close(self):
        self.stop.set()
        self.kill()
        self.thread.join(1)
        self.kill()
        if self.proc:
            self.proc.wait(timeout=2)
            self.proc.stdout.close()
            self.proc.stdin.close()

    def run(self):
        prev = None
        visit = 0
        try:
            while not self.stop.wait(0.30):
                sample = None
                try:
                    version = self.policy.version
                    if self.allowed and not self.policy.private:
                        h = foreground()
                        if h:
                            path = app_path(h)
                            app = path.name.lower()
                            kind = APPS.get(app)
                            if (
                                app == "chatgpt.exe"
                                and "openai.codex_" not in str(path).lower()
                            ):
                                kind = None
                            if kind in self.allowed and not self.policy.blocked(app):
                                scene = identify(kind, self.read(h, kind))
                                if (
                                    scene
                                    and h == foreground()
                                    and self.policy.version == version
                                    and kind in self.allowed
                                ):
                                    sample = (app, h, scene, version)
                except (OSError, ValueError, UnicodeError):
                    self.kill()
                # Revisiting the same chat after a switch or an unknown sample
                # does not authorize results from the earlier visit.
                if sample != prev:
                    visit += 1
                self.sample = (
                    (*sample, time.monotonic(), visit)
                    if sample and sample == prev
                    else None
                )
                prev = sample
        finally:
            self.kill()
