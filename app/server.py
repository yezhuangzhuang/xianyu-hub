"""FastAPI 服务：多账号消息工作台（自用）。"""
import asyncio
import logging
import shutil
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles

from . import db
from .config import BASE_DIR, MAX_ACCOUNTS, PROFILE_DIR
from .browser_pool import BrowserPool
from .collector import Collector

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("server")

pool = BrowserPool()
collector = Collector(pool)
_login_tasks: dict[int, asyncio.Task] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    # 上次进程退出时残留的「登录中」状态复位
    for a in db.list_accounts():
        if a["status"] == "logging_in":
            db.update_account(a["id"], status="offline", last_error="上次登录未完成")
    await collector.start()
    try:
        yield
    finally:
        await collector.stop()
        await pool.close_all()


app = FastAPI(title="闲鱼多账号工作台", lifespan=lifespan)
STATIC_DIR = BASE_DIR / "app" / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def no_cache(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


# ─── 概览 ───

@app.get("/api/status")
def status():
    accs = db.list_accounts()
    return {
        "max_accounts": MAX_ACCOUNTS,
        "account_count": len(accs),
        "online": sum(1 for a in accs if a["status"] == "online"),
        "unread_total": sum(a["unread_total"] or 0 for a in accs),
        "poll_interval": db.get_poll_interval(),
    }


@app.post("/api/sync")
async def sync_now():
    asyncio.create_task(collector.sync_all_now())
    return {"ok": True}


@app.post("/api/settings")
async def update_settings(payload: dict):
    if "poll_interval" in payload:
        try:
            v = max(10, min(300, int(payload["poll_interval"])))
            db.set_setting("poll_interval", v)
        except (TypeError, ValueError):
            return JSONResponse({"ok": False, "error": "轮询间隔需为 10~300 的整数秒"}, status_code=400)
    return {"ok": True, "poll_interval": db.get_poll_interval()}


# ─── 账号 ───

@app.get("/api/accounts")
def accounts():
    return db.list_accounts()


@app.post("/api/accounts")
def add_account(payload: dict):
    name = (payload.get("name") or "").strip()
    if not name:
        return JSONResponse({"ok": False, "error": "请填写账号备注名"}, status_code=400)
    if len(name) > 30:
        return JSONResponse({"ok": False, "error": "备注名太长（最多 30 字）"}, status_code=400)
    aid = db.create_account(name)
    if aid is None:
        return JSONResponse({"ok": False, "error": f"最多只能管理 {MAX_ACCOUNTS} 个账号"}, status_code=400)
    return {"ok": True, "id": aid, "account": db.get_account(aid)}


@app.patch("/api/accounts/{aid}")
def edit_account(aid: int, payload: dict):
    acc = db.get_account(aid)
    if not acc:
        return JSONResponse({"ok": False, "error": "账号不存在"}, status_code=404)
    fields = {}
    if "name" in payload and str(payload["name"]).strip():
        fields["name"] = str(payload["name"]).strip()[:30]
    if "enabled" in payload:
        fields["enabled"] = 1 if payload["enabled"] else 0
    db.update_account(aid, **fields)
    return {"ok": True, "account": db.get_account(aid)}


@app.delete("/api/accounts/{aid}")
async def remove_account(aid: int):
    acc = db.get_account(aid)
    if not acc:
        return JSONResponse({"ok": False, "error": "账号不存在"}, status_code=404)
    task = _login_tasks.pop(aid, None)
    if task and not task.done():
        task.cancel()
    await pool.close_account(aid)
    db.delete_account(aid)
    prof = PROFILE_DIR / f"acc_{aid}"
    if prof.exists():
        shutil.rmtree(prof, ignore_errors=True)
    return {"ok": True}


@app.post("/api/accounts/{aid}/login")
async def login_account(aid: int):
    acc = db.get_account(aid)
    if not acc:
        return JSONResponse({"ok": False, "error": "账号不存在"}, status_code=404)
    old = _login_tasks.get(aid)
    if old and not old.done():
        return {"ok": True, "message": "登录窗口已打开，请在浏览器中完成扫码"}
    if acc["status"] == "logging_in":
        return {"ok": True, "message": "正在等待扫码登录"}

    async def _do_login():
        db.update_account(aid, status="logging_in", last_error="")
        ok, err = await pool.login(aid)
        if ok:
            db.update_account(aid, status="online", last_login_at=int(time.time()), last_error="")
            log.info("account %s logged in", aid)
            # 登录后立刻同步一次
            try:
                await collector.sync_account(aid)
            except Exception as e:
                log.warning("post-login sync failed: %s", e)
        else:
            db.update_account(aid, status="offline", last_error=err or "登录未完成")
            log.info("account %s login failed: %s", aid, err)
        _login_tasks.pop(aid, None)

    _login_tasks[aid] = asyncio.create_task(_do_login())
    await asyncio.sleep(0.2)
    return {"ok": True, "message": "已弹出登录窗口，请在浏览器中扫码登录"}


@app.post("/api/accounts/{aid}/debug")
async def debug_snapshot(aid: int):
    if not db.get_account(aid):
        return JSONResponse({"ok": False, "error": "账号不存在"}, status_code=404)
    try:
        return await collector.debug_snapshot(aid)
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:300]}, status_code=500)


# ─── 会话 / 消息 ───

@app.get("/api/conversations")
def conversations(account_id: int | None = None, unread: int = 0):
    return db.list_conversations(account_id=account_id, only_unread=bool(unread))


@app.get("/api/messages")
async def messages(account_id: int, conv_id: str):
    res = await collector.read_conversation(account_id, conv_id)
    return {
        "ok": res.get("ok", False),
        "error": res.get("error"),
        "conversation": db.get_conversation(account_id, conv_id),
        "messages": db.list_messages(account_id, conv_id),
    }


@app.post("/api/reply")
async def reply(payload: dict):
    try:
        aid = int(payload["account_id"])
        conv_id = str(payload["conv_id"])
        text = str(payload.get("text") or "")
    except (KeyError, TypeError, ValueError):
        return JSONResponse({"ok": False, "error": "参数不完整"}, status_code=400)
    res = await collector.send_reply(aid, conv_id, text)
    res["messages"] = db.list_messages(aid, conv_id)
    res["conversation"] = db.get_conversation(aid, conv_id)
    return res


# ─── 预留接口：批量上架 / 下架（后期接入，当前返回未实现） ───

@app.get("/api/accounts/{aid}/items")
def account_items(aid: int):
    return {"ok": False, "code": "not_implemented", "data": [],
            "message": "商品管理接口已预留，下个版本接入"}


@app.post("/api/items/batch")
def items_batch(payload: dict):
    return JSONResponse({
        "ok": False, "code": "not_implemented",
        "message": "批量上架/下架接口已预留，下个版本接入",
        "received": {"action": payload.get("action"), "account_ids": payload.get("account_ids"),
                     "item_ids": payload.get("item_ids")},
    }, status_code=501)
