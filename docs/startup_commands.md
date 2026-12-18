# 启动 / 重启命令合集说明

> 适用项目：`testplatv1`（热点平台 + we-rss 平台）
> 统一脚本：`/home/ceshi/testplatv1/restart_all.sh`
> 运行环境：Ubuntu，项目根目录 `/home/ceshi/testplatv1`

---

## 1. 平台与组件拓扑

外部流量由 **openresty/nginx**（域名 `hotplat.isxrtv.cn`）统一代理，**该代理无需本脚本管理，保持常驻即可**：

| 外部路径 | 转发目标 |
|---|---|
| `/wemp/*` | we-mp-rss（端口 **8001**） |
| 其余路径 | 前端 vite（端口 **5173**） |
| 前端 `/api`、`/rss` | 反向代理到 主应用 API（端口 **8000**） |
| 主应用 API(8000) 内部 | 反向代理 `/wemp/*` → 8001 |

四大组件一览：

| 组件 | 端口 | 启动命令（线上实测） | 说明 |
|---|---|---|---|
| 主应用 API | 8000 | `.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload` | 热点平台后端 |
| 前端 vite | 5173 | `npm run dev`（cwd: `web/frontend`） | 热点平台前端 |
| bridge daemon | — | `.venv/bin/python -m hot_content_bridge.cli daemon --full-sync` | 热榜采集调度 |
| we-mp-rss | 8001 | `python3 main.py -job True -init True`（cwd: `we-mp-rss`） | 微信 RSS 平台 |

> 注：前端曾出现重复 vite 进程（5173 与 5174 为同一项目两次启动），脚本重启前端时会自动清理 5174，仅保留 5173。

---

## 2. 统一启动 / 重启命令

脚本支持 6 个参数。无参数时默认为 `all`。

```bash
cd /home/ceshi/testplatv1

# 全量：热点平台三组件 + we-rss 全部重启
bash restart_all.sh all

# 仅热点平台：api + frontend + bridge（不动 we-rss）
bash restart_all.sh hot

# 各功能模块单独重启（便于调试）
bash restart_all.sh api        # 仅重启 主应用 API (8000)
bash restart_all.sh frontend   # 仅重启 前端 vite（清掉重复 5174，只留 5173）
bash restart_all.sh bridge     # 仅重启 bridge daemon（热榜采集）
bash restart_all.sh wemp       # 仅重启 we-mp-rss (8001)

# 等价于默认行为（不传参）
bash restart_all.sh            # == all
```

### 参数对照表

| 命令 | 重启范围 | 典型用途 |
|---|---|---|
| `all` | API + 前端 + bridge + we-mp-rss | 整站发布 / 全量生效 |
| `hot` | API + 前端 + bridge | 仅动热点平台，不动 we-rss |
| `api` | 仅 8000 | 改了 `app/` 后端逻辑后热重载 |
| `frontend` | 仅 5173 | 改了前端代码 / 清理重复 vite |
| `bridge` | 仅 bridge daemon | 热榜采集调度异常时 |
| `wemp` | 仅 8001 | 改了 `we-mp-rss/` 代码（如扫码/头像修复）后加载 |

---

## 3. 启动行为说明

- **重启方式**：先按端口 / 命令行精确杀旧进程，再 `nohup` 拉起新进程，PID 写入 `.pids/`，日志写入 `logs/`。
- **健康检查**：每个组件启动后做端口/HTTP 探活（`wait_http`），失败会提示对应日志路径：
  - API：`GET /api/status` 返回 `200`
  - 前端：`GET /` 返回 `200`
  - we-mp-rss：`GET /api/v1/wx/mps` 返回 `200` 或 `401`（401 = 服务就绪、需鉴权，属正常）
  - bridge：进程存活即视为成功
- **前端去重**：`frontend`/`hot`/`all` 重启前端前会 `kill_port` 5173 与 5174，并 `pkill` 残留 vite 进程，确保只有一个 vite。

---

## 4. 日志与 PID 路径

| 类型 | 路径 |
|---|---|
| 主应用 API 日志 | `logs/api.log` |
| 前端日志 | `logs/frontend.log` |
| bridge 日志 | `logs/daemon.log` |
| we-mp-rss 日志 | `logs/wemp.log` |
| PID 文件 | `.pids/{api,frontend,bridge,wemp}.pid` |

查看实时日志示例：

```bash
tail -f logs/wemp.log      # 观察 we-mp-rss 扫码/登录过程
tail -f logs/api.log       # 观察后端请求
```

---

## 5. 常用排查命令

```bash
# 查看四大组件进程
ps -ef | grep -E "uvicorn|node_modules/.bin/vite|hot_content_bridge|main.py -job" | grep -v grep

# 查看监听端口
ss -ltnp | grep -E ":8000|:8001|:5173|:5174"

# 单独验证 we-mp-rss 是否就绪
curl -s -o /dev/null -w "%{http_code}\n" --max-time 3 http://localhost:8001/api/v1/wx/mps

# 验证头像修复（本地文件经 8001 返回 200 即生效）
curl -s -o /dev/null -w "%{http_code}\n" --max-time 3 http://localhost:8001/files/avatars/<文件名>.png
```

---

## 6. 注意事项

1. **openresty 不在本脚本管理范围**，勿随意重启；其 `/wemp` 代理指向 8001，wemp 重启后代理自动恢复。
2. **API/bridge 使用 `.venv` 虚拟环境**（`/home/ceshi/testplatv1/.venv/bin/python`）；**we-mp-rss 使用系统 `python3`**，两者环境不同，不要混用。
3. 若 `wemp` 重启后微信扫码仍报"系统错误"，请提供扫码时段的 `logs/wemp.log` 进一步定位（可能：二维码选择器失效、跳转 URL 不含 `cgi-bin/home` 致 predicate 超时）。
