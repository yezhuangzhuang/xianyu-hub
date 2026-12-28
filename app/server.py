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
from .xy.login_service import login_manager

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("server")

# v2 起主链路改为协议层（HTTP 扫码 + WS），v1 的浏览器池/采集器不再启动
pool = BrowserPool()
collector = Collector(pool)
_login_tasks: dict[int, asyncio.Task] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    # 进程重启后，上次的在线/登录中状态都作废（M2 接入 WS 后由 Worker 重新上报）
    for a in db.list_accounts():
        if a["status"] in ("logging_in", "online"):
            db.update_account(a["id"], status="offline", last_error="" if a["status"] == "online" else "上次登录未完成")
    try:
        yield
    finally:
        pass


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

def _safe_account(acc: dict | None) -> dict | None:
    """对外返回账号信息时去掉敏感字段（cookie 等）。"""
    if not acc:
        return acc
    return {k: v for k, v in acc.items() if k not in ("cookie", "device_id", "unb")}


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
    return {"ok": True, "id": aid, "account": _safe_account(db.get_account(aid))}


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
    return {"ok": True, "account": _safe_account(db.get_account(aid))}


@app.delete("/api/accounts/{aid}")
async def remove_account(aid: int):
    acc = db.get_account(aid)
    if not acc:
        return JSONResponse({"ok": False, "error": "账号不存在"}, status_code=404)
    login_manager.cancel(aid)
    db.delete_account(aid)
    prof = PROFILE_DIR / f"acc_{aid}"
    if prof.exists():
        shutil.rmtree(prof, ignore_errors=True)
    return {"ok": True}


# ─── v2：HTTP 扫码登录（二维码直接画在网页弹窗里，不再弹浏览器） ───

@app.post("/api/accounts/{aid}/qr_start")
async def qr_start(aid: int):
    acc = db.get_account(aid)
    if not acc:
        return JSONResponse({"ok": False, "error": "账号不存在"}, status_code=404)
    db.update_account(aid, status="logging_in", last_error="")
    sess = login_manager.start(aid)
    return {"ok": True, **{k: sess.get(k) for k in ("state", "status_text", "qr_png")}}


@app.get("/api/accounts/{aid}/qr_status")
async def qr_status(aid: int):
    sess = login_manager.get(aid) or {"state": "idle", "status_text": "", "qr_png": ""}
    if sess.get("state") in ("expired", "error", "cancelled"):
        acc = db.get_account(aid)
        if acc and acc["status"] == "logging_in":
            db.update_account(aid, status="offline", last_error=sess.get("status_text") or "")
    return {"ok": True, **{k: sess.get(k) for k in ("state", "status_text", "qr_png", "error")}}


@app.post("/api/accounts/{aid}/qr_cancel")
async def qr_cancel(aid: int):
    login_manager.cancel(aid)
    acc = db.get_account(aid)
    if acc and acc["status"] == "logging_in":
        db.update_account(aid, status="offline", last_error="已取消登录")
    return {"ok": True}


@app.post("/api/accounts/{aid}/debug")
async def debug_snapshot(aid: int):
    return JSONResponse({"ok": False, "error": "v2 已改用协议层，不再支持网页快照"}, status_code=410)


# ─── 会话 / 消息（M2 接入 WS 后启用实时读写） ───

@app.get("/api/conversations")
def conversations(account_id: int | None = None, unread: int = 0):
    return db.list_conversations(account_id=account_id, only_unread=bool(unread))


@app.get("/api/messages")
async def messages(account_id: int, conv_id: str):
    return {
        "ok": True,
        "conversation": db.get_conversation(account_id, conv_id),
        "messages": db.list_messages(account_id, conv_id),
    }


@app.post("/api/reply")
async def reply(payload: dict):
    return JSONResponse({"ok": False, "error": "消息通道（M2）尚未接入，暂时不能发送"}, status_code=501)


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
