# 闲鱼多账号工作台（自用版）

给个人用的轻量多闲鱼账号工作台：**多账号消息聚合管理**（核心），批量上架/下架已预留接口（后续版本接入）。
上限 **10 个账号**，每个账号一个独立的 Chromium 配置目录（cookie / 本地存储 / 指纹各自隔离）。

## 启动

双击 `start.bat`（首次会自动建 `.venv` 装依赖），或：

```bash
.venv\Scripts\python.exe run.py
```

然后浏览器打开 <http://127.0.0.1:8765>。

## 使用流程

1. 左侧「＋ 添加」→ 输入备注名 → 确定后会弹出一个独立的浏览器窗口。
2. 在弹出的窗口里用闲鱼 App 扫码（或短信）登录，登录成功后窗口自动关闭。
3. 后台开始轮询该账号的消息页，会话列表汇总到中间栏；顶部可调轮询间隔（15~120 秒）。
4. 点开会话实时读取聊天记录；底部输入回复，Enter 发送。
5. 某个号掉线时，账号行会出现「登录」按钮，重点一次扫码即可。

## 目录结构

```
app/
  config.py        全局配置（账号上限、轮询间隔、UA、反检测脚本）
  db.py            SQLite：账号 / 会话 / 消息 / 设置
  browser_pool.py  浏览器池：每账号一个持久化 profile，登录弹窗
  collector.py     轮询采集、打开会话、回复、调试快照
  js_probes.py     页面内 JS 提取脚本（选择器集中在这里改）
  server.py        FastAPI 路由 + 静态页
  static/          前端（index.html / app.js / style.css）
data/
  hub.db           数据库
  profiles/acc_<id>/  各账号独立的 Chromium 用户目录
  debug/           调试快照、网络接口日志（net_<id>.log）
```

## 主要接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/status` | 概览（在线数、未读数、轮询间隔） |
| GET/POST | `/api/accounts` | 账号列表 / 新增（上限 10） |
| PATCH/DELETE | `/api/accounts/{aid}` | 改名、启停 / 删除（连带清理 profile） |
| POST | `/api/accounts/{aid}/login` | 弹出登录窗口并等待扫码 |
| POST | `/api/accounts/{aid}/debug` | 抓取当前消息页 HTML / 截图（调解析用） |
| GET | `/api/conversations` | 会话列表，可按 `account_id`、`unread` 过滤 |
| GET | `/api/messages?account_id=&conv_id=` | 实时打开会话并返回聊天记录 |
| POST | `/api/reply` | 发送回复 `{account_id, conv_id, text}` |
| POST | `/api/sync` | 立即同步所有在线账号 |
| POST | `/api/settings` | 修改轮询间隔 `{poll_interval}` |
| GET | `/api/accounts/{aid}/items` | **预留**：商品列表（当前返回 not_implemented） |
| POST | `/api/items/batch` | **预留**：批量上下架（当前返回 501 not_implemented） |

## 注意

- 自用、账号少（先 2 个，上限 10 个）、轮询频率别调太低。所有号同 IP 同设备登录存在被平台关联的风控风险，别用来做违规操作。
- 页面结构可能随闲鱼改版变化；解析逻辑都集中在 `app/js_probes.py`，用 `/api/accounts/{aid}/debug` 的快照可以快速重新校准。

---

## v2 进度（协议版，2026-12-28 起）

方案见 `docs/方案v2-协议版.md`（HTTP 扫码登录 + WebSocket 长连接，只做消息提醒 + 多账号聊天）。

- [x] **M1 扫码登录**：网页弹窗里直接出二维码（`POST /api/accounts/{aid}/qr_start`），手机闲鱼扫码确认后 Cookie 自动落库；不再弹自动化浏览器窗口。登录逻辑在 `app/xy/`（`qr_login.py` 扫码流程、`build_cookies.py` 初始环境 Cookie、`gen_tfstk.js`/`et_f.js` 需系统有 Node）。
- [ ] **M2 WS 消息通道**：收推送 / 会话列表 / 历史 / 发消息 / 断线重连
- [ ] **M3 提醒**：桌面通知 + 声音 + 未读角标
- [ ] **M4 风控保护**：冷静期 / 连续失败暂停 / 需验证提示 / 夜间模式
- [ ] **M5** 小号稳定后再加号

## 致谢与协议

- 本项目的协议层实现（`app/xy/qr_login.py`、`app/xy/build_cookies.py`、`app/xy/gen_tfstk.js`、`app/xy/et_f.js` 等）参考/改自开源项目 [GuDong2003/xianyu-auto-reply-fix](https://github.com/GuDong2003/xianyu-auto-reply-fix)（AGPL-3.0），相关思路来自社区对闲鱼网页版协议的研究（`cv-cat/XianYuApis` 等）。
- 因此本项目整体以 **AGPL-3.0** 协议开源，详见 `LICENSE`。
- 仅供学习与个人自用；请勿用于违反平台规则的用途，使用风险自负。
