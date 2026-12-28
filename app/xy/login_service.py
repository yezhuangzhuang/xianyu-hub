"""HTTP 扫码登录管理：每个账号一个登录会话，后台线程轮询扫码状态。"""
import base64
import io
import threading
import time

import qrcode

from .. import db
from .qr_login import qrcode_login_lite
from .xy_utils import cookie_dict_to_str

# 会话状态：starting / waiting(NEW) / scanned(SCANNED) / confirming / success / expired / error
_ACTIVE_STATES = ("starting", "waiting", "scanned", "confirming")


def _qr_png_data_url(text: str) -> str:
    img = qrcode.make(text)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


class QRLoginManager:
    def __init__(self):
        self._sessions: dict[int, dict] = {}
        self._lock = threading.Lock()

    def get(self, aid: int) -> dict | None:
        return self._sessions.get(aid)

    def start(self, aid: int) -> dict:
        with self._lock:
            cur = self._sessions.get(aid)
            if cur and cur["state"] in _ACTIVE_STATES:
                return dict(cur)
            sess = {
                "state": "starting",
                "status_text": "正在生成二维码…",
                "qr_png": "",
                "error": "",
                "started_at": int(time.time()),
            }
            self._sessions[aid] = sess
        threading.Thread(target=self._run, args=(aid, sess), daemon=True).start()
        return dict(sess)

    def cancel(self, aid: int):
        with self._lock:
            s = self._sessions.get(aid)
            if s and s["state"] in _ACTIVE_STATES:
                s["state"] = "cancelled"
                s["status_text"] = "已取消"

    def _run(self, aid: int, sess: dict):
        def on_qr_url(url: str):
            try:
                sess["qr_png"] = _qr_png_data_url(url)
            except Exception:
                pass
            if sess["state"] == "starting":
                sess["state"] = "waiting"
                sess["status_text"] = "请用闲鱼 App 扫码"

        def on_status(status: str):
            if sess["state"] == "cancelled":
                raise RuntimeError("已取消")
            if sess["state"] == "cancelled":
                return
            if status == "NEW":
                sess["state"] = "waiting"
                sess["status_text"] = "请用闲鱼 App 扫码"
            elif status == "SCANNED":
                sess["state"] = "scanned"
                sess["status_text"] = "已扫码，请在手机上点确认"
            elif status == "CONFIRMED":
                sess["state"] = "confirming"
                sess["status_text"] = "已确认，正在完成登录…"

        try:
            cookies, info = qrcode_login_lite(
                poll_interval=2.0, timeout=180, show_qrcode_in_terminal=False,
                on_qr_url=on_qr_url, on_status=on_status,
            )
            cookie_str = cookie_dict_to_str(cookies)
            db.update_account(
                aid, cookie=cookie_str, device_id=info.get("device_id", ""),
                nick=info.get("tracknick", ""), unb=info.get("unb", ""),
                status="online", last_login_at=int(time.time()), last_error="",
            )
            sess["state"] = "success"
            sess["status_text"] = "登录成功"
            sess["qr_png"] = ""
        except Exception as e:
            msg = str(e)
            if sess["state"] == "cancelled":
                return
            if "过期" in msg or "超时" in msg:
                sess["state"] = "expired"
                sess["status_text"] = "二维码已过期，请重新获取"
            else:
                sess["state"] = "error"
                sess["status_text"] = "登录失败"
            sess["error"] = msg[:300]
            sess["qr_png"] = ""


login_manager = QRLoginManager()
