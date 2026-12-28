"""浏览器池：每个闲鱼账号一个独立的持久化 Chromium 配置目录（天然隔离 cookie / 本地存储 / 指纹）。"""
import asyncio
import time
from pathlib import Path

from playwright.async_api import async_playwright, BrowserContext, Page

from .config import (PROFILE_DIR, IM_URL, GOOFISH_HOME, UA, LAUNCH_ARGS,
                     STEALTH_JS, REAL_LOGIN_COOKIES, LOGIN_TIMEOUT)


class Session:
    def __init__(self, aid: int, ctx: BrowserContext, page: Page, headed: bool):
        self.aid = aid
        self.ctx = ctx
        self.page = page
        self.headed = headed
        self.lock = asyncio.Lock()      # 同一账号同时只做一个操作
        self.last_used = time.time()
        self.closed = False

    def touch(self):
        self.last_used = time.time()


class BrowserPool:
    def __init__(self):
        self._pw = None
        self._sessions: dict[int, Session] = {}
        self._starting: dict[int, asyncio.Lock] = {}

    async def _ensure_pw(self):
        if self._pw is None:
            self._pw = await async_playwright().start()

    def _profile(self, aid: int) -> Path:
        p = PROFILE_DIR / f"acc_{aid}"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _lock_for(self, aid: int) -> asyncio.Lock:
        if aid not in self._starting:
            self._starting[aid] = asyncio.Lock()
        return self._starting[aid]

    def get_session(self, aid: int) -> Session | None:
        s = self._sessions.get(aid)
        if s and s.closed:
            self._sessions.pop(aid, None)
            return None
        return s

    async def open_session(self, aid: int, headed: bool, start_url: str | None = None) -> Session:
        """打开（或复用）账号会话。同一时刻一个账号只能有一个 context（profile 目录独占）。"""
        async with self._lock_for(aid):
            existing = self.get_session(aid)
            if existing and not existing.closed:
                if existing.headed == headed:
                    return existing
                await self._close_session(aid)

            await self._ensure_pw()
            ctx = await self._pw.chromium.launch_persistent_context(
                user_data_dir=str(self._profile(aid)),
                headless=not headed,
                args=LAUNCH_ARGS,
                ignore_default_args=["--enable-automation"],
                user_agent=UA,
                locale="zh-CN",
                viewport={"width": 1440, "height": 900},
            )
            await ctx.add_init_script(STEALTH_JS)
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()

            sess = Session(aid, ctx, page, headed)
            ctx.on("close", lambda *_: setattr(sess, "closed", True))
            self._sessions[aid] = sess

            if start_url:
                try:
                    await page.goto(start_url, wait_until="domcontentloaded", timeout=45000)
                except Exception:
                    pass  # 页面加载超时不一定致命，留给后续判断
            return sess

    async def _close_session(self, aid: int):
        s = self._sessions.pop(aid, None)
        if not s:
            return
        s.closed = True
        try:
            await s.ctx.close()
        except Exception:
            pass

    async def close_account(self, aid: int):
        async with self._lock_for(aid):
            await self._close_session(aid)

    async def close_idle(self, idle_seconds: int):
        now = time.time()
        for aid, s in list(self._sessions.items()):
            if s.headed:        # 登录窗口不自动关
                continue
            if now - s.last_used > idle_seconds and not s.lock.locked():
                await self._close_session(aid)

    async def close_all(self):
        for aid in list(self._sessions.keys()):
            await self._close_session(aid)
        if self._pw:
            try:
                await self._pw.stop()
            except Exception:
                pass
            self._pw = None

    # ─── 登录态 ───

    @staticmethod
    async def is_logged_in(ctx: BrowserContext) -> bool:
        try:
            cookies = await ctx.cookies()
            names = {c.get("name") for c in cookies}
            return any(n in names for n in REAL_LOGIN_COOKIES)
        except Exception:
            return False

    async def login(self, aid: int) -> tuple[bool, str]:
        """弹出有头浏览器让用户扫码/短信登录，检测到登录态即返回并关闭窗口。"""
        sess = await self.open_session(aid, headed=True, start_url=IM_URL)
        page = sess.page
        deadline = time.time() + LOGIN_TIMEOUT
        try:
            while time.time() < deadline:
                if sess.closed or page.is_closed():
                    return False, "登录窗口被关闭"
                if await self.is_logged_in(sess.ctx):
                    # 登录成功：给页面一点时间落 cookie / 跳转
                    await asyncio.sleep(1.5)
                    return True, ""
                await asyncio.sleep(2)
            return False, "等待登录超时"
        finally:
            # 登录后关闭有头窗口；后续轮询用无头 session 按需重新拉起
            await self.close_account(aid)
