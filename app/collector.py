"""消息采集 / 会话操作 / 回复。

设计：
- 每个账号独立持久化浏览器 profile，互不串 cookie。
- 后台每隔 poll_interval 秒轮询在线账号的消息页，抓取会话列表汇总到 SQLite。
- 用户点开某个会话时，再实时点开该会话抓聊天记录（DOM 启发式提取）。
- 所有页面操作按账号串行（Session.lock）；账号之间最多 2 个并发，降低风控压力。
"""
import asyncio
import json
import logging
import random
import time
from pathlib import Path

from . import db
from .config import IM_URL, DEBUG_DIR, DEBUG_NET, IDLE_CLOSE_SECONDS
from .js_probes import SCRAPE_CONVS_JS, CLICK_CONV_JS, SCRAPE_MSGS_JS, SEND_MSG_JS, FIND_SEND_BTN_JS

log = logging.getLogger("collector")

MAX_CONCURRENT_ACCOUNTS = 2
META_PREFIX = "xyhub_meta:"


class Collector:
    def __init__(self, pool):
        self.pool = pool
        self._task: asyncio.Task | None = None
        self._stopping = False
        self._sem = asyncio.Semaphore(MAX_CONCURRENT_ACCOUNTS)
        self._hooked: set[int] = set()
        self._inflight: set[int] = set()
        self._lock = asyncio.Lock()   # 保护 _inflight

    # ─── 生命周期 ───

    async def start(self):
        self._stopping = False
        self._task = asyncio.create_task(self._loop())

    async def stop(self):
        self._stopping = True
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass

    async def _loop(self):
        await asyncio.sleep(2)
        while not self._stopping:
            try:
                await self._tick()
                await self.pool.close_idle(IDLE_CLOSE_SECONDS)
            except Exception as e:  # 轮询永不因单次异常退出
                log.exception("poll tick error: %s", e)
            await asyncio.sleep(5)

    async def _tick(self):
        accounts = db.list_accounts()
        interval = db.get_poll_interval()
        now = time.time()
        due = []
        for a in accounts:
            if not a["enabled"]:
                continue
            if a["status"] not in ("online", "error"):
                continue
            last = a["last_sync_at"] or 0
            if a["status"] == "online" and now - last >= interval:
                due.append(a["id"])
            elif a["status"] == "error" and now - last >= interval * 3:
                due.append(a["id"])
        if not due:
            return
        async def run(aid):
            async with self._lock:
                if aid in self._inflight:
                    return
                self._inflight.add(aid)
            try:
                await self.sync_account(aid)
            finally:
                async with self._lock:
                    self._inflight.discard(aid)
        await asyncio.gather(*(run(a) for a in due))

    # ─── 网络响应旁路记录（调接口用） ───

    def _hook_net(self, sess):
        if sess.aid in self._hooked:
            return
        self._hooked.add(sess.aid)
        aid = sess.aid
        log_path = DEBUG_DIR / f"net_{aid}.log"

        async def on_resp(resp):
            if not DEBUG_NET:
                return
            try:
                low = resp.url.lower()
                if not any(k in low for k in ("mtop", "h5api", "/im", "message", "session", "conversation", "chat")):
                    return
                ct = (resp.headers or {}).get("content-type", "")
                if "json" not in ct:
                    return
                if log_path.exists() and log_path.stat().st_size > 8 * 1024 * 1024:
                    return
                body = await resp.text()
                if not body:
                    return
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write(f"\n===== {db.fmt_ts(int(time.time()))} {resp.status} {resp.url[:400]}\n{body[:6000]}\n")
            except Exception:
                pass

        sess.page.on("response", on_resp)

    # ─── 工具 ───

    @staticmethod
    async def _wait_im_ready(page, timeout=20000):
        try:
            await page.wait_for_selector(
                '[class*="sidebar"], [class*="session"], [class*="conv"], [class*="im-main"]',
                timeout=timeout)
        except Exception:
            pass
        await page.wait_for_timeout(2500)

    async def _ensure_im_page(self, sess, force_reload=False):
        """确保账号页面停在消息页。调用方需已持有 sess.lock。"""
        page = sess.page
        self._hook_net(sess)
        url = page.url or ""
        if force_reload or "goofish.com/im" not in url:
            await page.goto(IM_URL, wait_until="domcontentloaded", timeout=45000)
            await self._wait_im_ready(page)
        return page

    async def _check_login(self, sess) -> bool:
        if await self.pool.is_logged_in(sess.ctx):
            return True
        db.update_account(sess.aid, status="offline", last_error="登录已失效，请点击「登录」重新扫码")
        await self.pool.close_account(sess.aid)
        return False

    # ─── 同步单个账号 ───

    async def sync_account(self, aid: int, reload: bool = True):
        acc = db.get_account(aid)
        if not acc:
            return
        try:
            sess = await self.pool.open_session(aid, headed=False)
        except Exception as e:
            db.update_account(aid, status="error", last_error=f"浏览器启动失败: {e}"[:300],
                              last_sync_at=int(time.time()))
            return
        async with sess.lock:
            sess.touch()
            try:
                if not await self._check_login(sess):
                    return
                page = await self._ensure_im_page(sess, force_reload=reload)
                convs = await page.evaluate(SCRAPE_CONVS_JS) or []
                for c in convs:
                    if not c.get("conv_id"):
                        continue
                    # 保留之前抓到的商品标题（列表启发式取不到时不清空）
                    old = db.get_conversation(aid, c["conv_id"])
                    if old and old.get("item_title") and not c.get("item_title"):
                        c["item_title"] = old["item_title"]
                    db.upsert_conversation(aid, c)
                db.update_account(aid, status="online", last_sync_at=int(time.time()), last_error="")
                log.info("synced account %s: %d conversations", aid, len(convs))
            except Exception as e:
                log.warning("sync account %s failed: %s", aid, e)
                db.update_account(aid, status="error", last_error=str(e)[:300],
                                  last_sync_at=int(time.time()))

    async def sync_all_now(self):
        for a in db.list_accounts():
            if a["enabled"] and a["status"] in ("online", "error"):
                await self.sync_account(a["id"])

    # ─── 打开会话 / 抓聊天记录 / 回复 ───

    async def _open_conv_locked(self, sess, conv: dict) -> bool:
        page = await self._ensure_im_page(sess, force_reload=True)
        args = {"peer_name": conv.get("peer_name") or "", "conv_id": conv.get("conv_id") or ""}
        ok = await page.evaluate(CLICK_CONV_JS, args)
        if not ok:
            await page.wait_for_timeout(2000)
            await self._wait_im_ready(page, timeout=10000)
            ok = await page.evaluate(CLICK_CONV_JS, args)
        if ok:
            await page.wait_for_timeout(2200)
        return bool(ok)

    async def read_conversation(self, aid: int, conv_id: str) -> dict:
        acc = db.get_account(aid)
        conv = db.get_conversation(aid, conv_id)
        if not acc or not conv:
            return {"ok": False, "error": "会话不存在"}
        sess = await self.pool.open_session(aid, headed=False)
        async with sess.lock:
            sess.touch()
            if not await self._check_login(sess):
                return {"ok": False, "error": "登录已失效"}
            opened = await self._open_conv_locked(sess, conv)
            msgs = await sess.page.evaluate(SCRAPE_MSGS_JS) or []
            if msgs:
                db.upsert_messages(aid, conv_id, msgs)
            db.clear_unread(aid, conv_id)
            db.update_account(aid, status="online", last_sync_at=int(time.time()), last_error="")
            return {"ok": True, "opened": opened, "count": len(msgs)}

    async def send_reply(self, aid: int, conv_id: str, text: str) -> dict:
        text = (text or "").strip()
        if not text:
            return {"ok": False, "error": "内容为空"}
        if len(text) > 500:
            return {"ok": False, "error": "单条内容过长"}
        conv = db.get_conversation(aid, conv_id)
        if not conv:
            return {"ok": False, "error": "会话不存在"}
        sess = await self.pool.open_session(aid, headed=False)
        async with sess.lock:
            sess.touch()
            if not await self._check_login(sess):
                return {"ok": False, "error": "登录已失效"}
            page = await self._ensure_im_page(sess, force_reload=True)
            args = {"peer_name": conv.get("peer_name") or "", "conv_id": conv_id}
            ok = await page.evaluate(CLICK_CONV_JS, args)
            if not ok:
                await page.wait_for_timeout(1800)
                ok = await page.evaluate(CLICK_CONV_JS, args)
            await page.wait_for_timeout(1500)
            res = await page.evaluate(SEND_MSG_JS, {"text": text})
            if not res or not res.get("ok"):
                return {"ok": False, "error": (res or {}).get("err", "未找到输入框")}
            await page.wait_for_timeout(400)
            clicked = await page.evaluate(FIND_SEND_BTN_JS)
            if not clicked:
                try:
                    await page.keyboard.press("Enter")
                except Exception:
                    pass
            await page.wait_for_timeout(1800)
            msgs = await page.evaluate(SCRAPE_MSGS_JS) or []
            if msgs:
                db.upsert_messages(aid, conv_id, msgs)
            now = int(time.time())
            db.upsert_conversation(aid, {
                "conv_id": conv_id, "peer_name": conv["peer_name"],
                "last_preview": f"我: {text}", "last_time": "刚刚", "last_ts": now, "unread": 0,
            })
            return {"ok": True}

    # ─── 调试快照：抓页面 HTML / 截图 / 左栏结构摘要，用于校准选择器 ───

    async def debug_snapshot(self, aid: int) -> dict:
        sess = await self.pool.open_session(aid, headed=False)
        async with sess.lock:
            sess.touch()
            page = await self._ensure_im_page(sess, force_reload=True)
            ts = time.strftime("%Y%m%d_%H%M%S")
            html_path = DEBUG_DIR / f"acc{aid}_im_{ts}.html"
            png_path = DEBUG_DIR / f"acc{aid}_im_{ts}.png"
            html_path.write_text(await page.content(), encoding="utf-8")
            try:
                await page.screenshot(path=str(png_path))
            except Exception:
                pass
            # 左栏候选行摘要
            summary = await page.evaluate(r"""() => {
                const t = (e) => (e.innerText || '').replace(/\u00a0/g,' ').trim();
                const out = [];
                Array.from(document.querySelectorAll('[class]')).forEach(el => {
                    const cls = (el.className && el.className.toString) ? el.className.toString() : '';
                    if (!/session|conv|sidebar|chat|message|contact|item|list/i.test(cls)) return;
                    const r = el.getBoundingClientRect();
                    if (r.width < 80 || r.height < 20) return;
                    out.push({ cls: cls.slice(0,120), tag: el.tagName, x: Math.round(r.left), y: Math.round(r.top),
                               w: Math.round(r.width), h: Math.round(r.height), n: el.children.length,
                               text: t(el).slice(0,80) });
                });
                return out.slice(0, 120);
            }""")
            (DEBUG_DIR / f"acc{aid}_im_{ts}.json").write_text(
                json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
            return {"ok": True, "html": str(html_path), "png": str(png_path)}
