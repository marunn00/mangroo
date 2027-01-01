import asyncio
import json
import logging
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta
from threading import Lock
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import dispatch
from .press_vectors import index_press
from .codex_reader import SNAPSHOT, local_only
from .synthesize import db, upgrade_snapshot

SEOUL = ZoneInfo("Asia/Seoul")
router = APIRouter(prefix="/api/v2/library", dependencies=[Depends(local_only)])
refresh_lock = Lock()


class FolderName(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=40)


class Membership(BaseModel):
    article_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    sample: bool
    saved: bool


class Schedule(BaseModel):
    enabled: bool


def initialize():
    with db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS folders(
                id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, daily INTEGER DEFAULT 0,
                last_run TEXT, checked TEXT DEFAULT '[]', failed TEXT DEFAULT '[]');
            CREATE TABLE IF NOT EXISTS bookmarks(
                folder INTEGER, article_id TEXT, sample INTEGER, title TEXT, published_at TEXT,
                PRIMARY KEY(folder, article_id));
            CREATE TABLE IF NOT EXISTS dispatches(
                folder INTEGER, article_id TEXT, url TEXT, payload TEXT,
                PRIMARY KEY(folder,article_id,url));
        """)


def resolve(conn, key, sample):
    if sample:
        return next((a for a in json.loads(SNAPSHOT.read_text())["analyses"] if a["id"] == key), None)
    row = conn.execute("SELECT result FROM v2_1 WHERE id=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


@router.get("/read/{key}")
def read(key: str, sample: bool = False):
    with db() as conn:
        data = resolve(conn, key, sample)
    if not data:
        raise HTTPException(404, "저장된 분석을 찾지 못했습니다.")
    from .unified_bridge import attach
    try:
        return attach(upgrade_snapshot(data))
    except (KeyError, ValueError, TypeError, IndexError):
        raise HTTPException(409, "저장된 인용과 원문이 일치하지 않습니다.") from None


@router.get("")
def library():
    with db() as conn:
        conn.execute("BEGIN")
        folders = {k: dict(id=k, name=name, daily=bool(daily), last_run=stamp,
                           checked=json.loads(ok), failed=json.loads(failed), articles=[], news=[])
                   for k, name, daily, stamp, ok, failed in conn.execute("SELECT * FROM folders ORDER BY id")}
        for folder, key, sample, title, published in conn.execute("SELECT * FROM bookmarks ORDER BY rowid DESC"):
            folders[folder]["articles"].append(dict(id=key, sample=bool(sample), title=title, published_at=published))
        for folder, raw in conn.execute("SELECT folder,payload FROM dispatches ORDER BY json_extract(payload,'$.published_at') DESC"):
            item = json.loads(raw)
            folders[folder]["news"].append(dict(item, url_key=json.dumps(dispatch.url_key(item["url"]))))
        archive = []
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='historical_corpus'").fetchone():
            archive = [dict(channel=c, count=n, start=start, end=end) for c, n, start, end in conn.execute(
                "SELECT channel,count(DISTINCT url),min(published_at),max(published_at) FROM historical_corpus GROUP BY channel")]
    return dict(folders=list(folders.values()), archive=archive)


@router.post("/folders")
def create(body: FolderName):
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO folders(name) VALUES(?)", (body.name,))
    return library()


def require_folder(conn, folder):
    if not conn.execute("SELECT 1 FROM folders WHERE id=?", (folder,)).fetchone():
        raise HTTPException(404, "폴더를 찾지 못했습니다.")


@router.post("/{folder}/save")
def save(folder: int, body: Membership):
    with db() as conn:
        require_folder(conn, folder)
        args = folder, body.article_id
        if body.saved:
            data = resolve(conn, body.article_id, body.sample)
            if not data:
                raise HTTPException(404, "먼저 저장된 분석을 열어 주세요.")
            article = data["article"]
            conn.execute("INSERT OR IGNORE INTO bookmarks VALUES(?,?,?,?,?)",
                         (*args, body.sample, article["title"], article.get("published_at", "")))
        else:
            conn.execute("DELETE FROM bookmarks WHERE folder=? AND article_id=?", args)
            conn.execute("DELETE FROM dispatches WHERE folder=? AND article_id=?", args)
    return library()


@router.post("/{folder}/daily")
def daily(folder: int, body: Schedule):
    with db() as conn:
        require_folder(conn, folder)
        conn.execute("UPDATE folders SET daily=? WHERE id=?", (body.enabled, folder))
    return library()


def refresh(folder=None, *, now=None):
    if not refresh_lock.acquire(blocking=folder is None):
        raise HTTPException(409, "이미 뒷소식을 확인하고 있습니다.")
    try:
        now = now or datetime.now(SEOUL)
        with db() as conn:
            if folder is not None:
                require_folder(conn, folder)
                selected = [folder]
            else:
                if now.hour < 7:
                    return
                selected = [row[0] for row in conn.execute(
                    "SELECT id FROM folders WHERE daily=1 AND coalesce(last_run,'')<?",
                    (now.replace(hour=7, minute=0, second=0, microsecond=0).isoformat(),))]
            articles, members = {}, {}
            for fid in selected:
                for key, sample in conn.execute("SELECT article_id,sample FROM bookmarks WHERE folder=? AND published_at!=''", (fid,)):
                    data = resolve(conn, key, sample)
                    if data and data["article"].get("url"):
                        articles[key] = dict(data["article"], id=key)
                        members.setdefault(fid, set()).add(key)
        if not articles:
            if folder is not None:
                raise HTTPException(422, "발행일과 원문 주소가 있는 기사를 먼저 담아 주세요.")
            return
        result = dispatch.collect(list(articles.values()))
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for fid, keys in members.items():
                if folder is None and not conn.execute("SELECT 1 FROM folders WHERE id=? AND daily=1", (fid,)).fetchone():
                    continue
                keys.intersection_update(r[0] for r in conn.execute("SELECT article_id FROM bookmarks WHERE folder=?", (fid,)))
                previous = [json.loads(r[0]) for r in conn.execute("SELECT payload FROM dispatches WHERE folder=?", (fid,))]
                for item in result["items"]:
                    key = item["article_id"]
                    if key not in keys or dispatch.duplicate(item, [r for r in previous if r["article_id"] == key]):
                        continue
                    conn.execute("INSERT OR IGNORE INTO dispatches VALUES(?,?,?,?)", (fid, key, item["url"], json.dumps(item)))
                    previous.append(item)
                conn.execute("UPDATE folders SET last_run=?,checked=?,failed=? WHERE id=?",
                             (now.isoformat(), json.dumps(result["checked"]), json.dumps(result["failed"]), fid))
    finally:
        refresh_lock.release()


@router.post("/{folder}/refresh")
def check(folder: int):
    refresh(folder)
    return library()


async def morning():
    while True:
        try:
            await asyncio.to_thread(refresh)
        except Exception:
            logging.getLogger(__name__).warning("아침 뒷소식을 갱신하지 못했습니다.")
        now = datetime.now(SEOUL)
        target = now.replace(hour=7, minute=0, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())


async def press_updates():
    while True:
        await asyncio.sleep(30 * 60)
        try:
            await asyncio.to_thread(dispatch.sync_press)
            await asyncio.to_thread(index_press)
        except Exception:
            logging.getLogger(__name__).warning("공개 뉴스를 갱신하지 못했습니다.")


async def journal_updates():
    import sys
    from pathlib import Path
    while True:
        # RSS refreshes twice an hour; the historical index needs one pass per day.
        await asyncio.sleep(24 * 3600)
        process = await asyncio.create_subprocess_exec(sys.executable, "-B", "-m", "backend.journal_index",
                                                       cwd=Path(__file__).resolve().parents[1])
        try:
            # Bound provider stalls independently from request handling and service shutdown.
            async with asyncio.timeout(15 * 60):
                if await process.wait():
                    logging.warning("장기 자료 색인 갱신 실패")
        except TimeoutError:
            logging.warning("장기 자료 수집 시간 초과")
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()


@asynccontextmanager
async def lifespan(app):
    initialize()
    tasks = [asyncio.create_task(morning()), asyncio.create_task(press_updates()), asyncio.create_task(journal_updates())]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
