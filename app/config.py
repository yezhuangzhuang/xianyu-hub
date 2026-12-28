"""全局配置与路径。"""
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PROFILE_DIR = DATA_DIR / "profiles"      # 每个账号一个独立 Chromium 配置目录
DEBUG_DIR = DATA_DIR / "debug"           # 调试快照（截图 / HTML / 网络日志）
DB_PATH = DATA_DIR / "hub.db"

for _d in (DATA_DIR, PROFILE_DIR, DEBUG_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# 账号上限（闲管家普通会员也是 10 个）
MAX_ACCOUNTS = 10

# 默认轮询间隔（秒）。实际每次会加 ±20% 随机抖动，避免机械节奏。
DEFAULT_POLL_INTERVAL = 30
# 单个账号页面在内存里闲置多久后自动关闭（秒），下次轮询再按需拉起
IDLE_CLOSE_SECONDS = 900
# 扫码登录等待上限（秒）
LOGIN_TIMEOUT = 600

GOOFISH_HOME = "https://www.goofish.com"
IM_URL = "https://www.goofish.com/im"

# 登录态 cookie（HttpOnly，游客态没有）
REAL_LOGIN_COOKIES = ("unb", "tracknick", "sgcookie", "_unb")

# 真实桌面 UA —— 缺省会带 HeadlessChrome 被闲鱼拦截
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# 反检测注入脚本
STEALTH_JS = """() => {
    try { Object.defineProperty(navigator, 'webdriver', { get: () => undefined }); } catch(e){}
    try { Object.defineProperty(navigator, 'languages', { get: () => ['zh-CN','zh','en'] }); } catch(e){}
}"""

LAUNCH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--no-first-run",
    "--no-default-browser-check",
]

DEBUG_NET = True  # 把拦截到的 JSON 接口摘要写入 data/debug/net_*.log，方便调解析
