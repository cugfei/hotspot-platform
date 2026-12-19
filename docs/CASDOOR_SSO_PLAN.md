# Casdoor 统一登录实施计划（可执行命令 Spec）

> 目标：热点平台通过 Casdoor（`https://sso.yizhidao858.com`）实现统一用户登录，支持使用 Casdoor 账号 `admin` 测试；
> 登录后复用平台现有 `X-Session-Token` 会话与 RBAC（`super_admin` / `user`）。
> 协议：OIDC Authorization Code + PKCE（S256），不落地 Casdoor 用户密码，不在代码/仓库中写入任何密钥。

## 0. 前置事实（已探测）

```bash
# OIDC 发现端点
curl -sS https://sso.yizhidao858.com/.well-known/openid-configuration | python3 -m json.tool
# issuer                 = https://sso.yizhidao858.com
# authorization_endpoint = https://sso.yizhidao858.com/login/oauth/authorize
# token_endpoint         = https://sso.yizhidao858.com/api/login/oauth/access_token
# userinfo_endpoint      = https://sso.yizhidao858.com/api/userinfo
# jwks_uri               = https://sso.yizhidao858.com/.well-known/jwks
# end_session_endpoint   = https://sso.yizhidao858.com/api/logout

# 运行环境依赖（已安装）
.venv/bin/python -c "import httpx, authlib, cryptography, dotenv; print('deps ok')"
```

现有认证链路：`app/api/auth.py`（`create_session` / `require_auth` / `log_login_attempt`）、`User` 表（`app/models.py`）、前端 `AuthContext`（`localStorage: trendradar_token / trendradar_user`）。
仓库现有 `app/api/sso.py` 是 we-mp-rss 的旧 SSO，**不改动**；Casdoor 作为新的 `/api/auth/casdoor/*` 路由接入。

## 1. Casdoor 侧：创建专用 Application（只做一次，幂等）

在 Casdoor 管理员会话下创建应用 `admin/hotspot-platform`，配置回调地址，取回 `clientId` / `clientSecret` 写入本地 `.env`（`.gitignore` 已忽略 `.env`）。

将新增脚本 `scripts/casdoor_provision.py`，行为：

1. `POST {CASDOOR_ENDPOINT}/api/login`，JSON：`{"application":"app-built-in","organization":"built-in","username":$CASDOOR_ADMIN_USER,"password":$CASDOOR_ADMIN_PASSWORD,"type":"login"}`，保存 `casdoor_session_id` Cookie。
2. `GET /api/get-application?id=admin/hotspot-platform`：已存在则跳过创建。
3. 不存在则复制 `admin/app-built-in` 配置，修改：
   - `name="hotspot-platform"`、`displayName="Hotspot Platform"`、`organization="built-in"`
   - `clientId=secrets.token_hex(10)`、`clientSecret=secrets.token_hex(20)`
   - `redirectUris=["http://localhost:8000/api/auth/casdoor/callback","http://127.0.0.1:8000/api/auth/casdoor/callback","http://localhost:5173/api/auth/casdoor/callback","http://127.0.0.1:5173/api/auth/casdoor/callback","https://hotplat.isxrtv.cn/api/auth/casdoor/callback"]`
   - `grantTypes=["authorization_code","refresh_token"]`
   - `enablePassword=true`、`enableSignUp=false`（只允许 Casdoor 已有用户登录）
   - 调用 `POST /api/add-application`。
4. 再次 `GET /api/get-application?id=admin/hotspot-platform` 校验，并 upsert `.env`（保留其他行，只更新 `CASDOOR_*`）：
   ```dotenv
   CASDOOR_ENABLED=true
   CASDOOR_ENDPOINT=https://sso.yizhidao858.com
   CASDOOR_CLIENT_ID=<clientId>
   CASDOOR_CLIENT_SECRET=<clientSecret>
   CASDOOR_ORGANIZATION=built-in
   CASDOOR_APPLICATION=hotspot-platform
   CASDOOR_REDIRECT_URI=http://localhost:8000/api/auth/casdoor/callback
   CASDOOR_SCOPES=openid profile email
   CASDOOR_STATE_SECRET=<secrets.token_hex(32)>
   ```
5. 打印校验结果（不打印 clientSecret 明文，仅打印前 6 位）。

执行命令（测试凭据通过环境变量传入，不写入文件）：

```bash
read -r -p "Casdoor admin username: " CASDOOR_ADMIN_USER
read -r -s -p "Casdoor admin password: " CASDOOR_ADMIN_PASSWORD; echo
export CASDOOR_ADMIN_USER CASDOOR_ADMIN_PASSWORD
.venv/bin/python scripts/casdoor_provision.py
unset CASDOOR_ADMIN_PASSWORD
```

验收：

```bash
grep -E '^CASDOOR_(ENABLED|ENDPOINT|CLIENT_ID|ORGANIZATION|APPLICATION|REDIRECT_URI)=' .env
# 期望：CASDOOR_CLIENT_ID 非空、CASDOOR_CLIENT_SECRET 非空（不回显）
```

## 2. 后端配置与数据模型

### 2.1 `.env.example`（新增，提交）
只写占位符，不含真实值：

```dotenv
CASDOOR_ENABLED=false
CASDOOR_ENDPOINT=https://sso.yizhidao858.com
CASDOOR_CLIENT_ID=
CASDOOR_CLIENT_SECRET=
CASDOOR_ORGANIZATION=built-in
CASDOOR_APPLICATION=hotspot-platform
CASDOOR_REDIRECT_URI=http://localhost:8000/api/auth/casdoor/callback
CASDOOR_SCOPES=openid profile email
CASDOOR_STATE_SECRET=
```

### 2.2 `app/services/casdoor_service.py`（新增）

职责与函数签名：

- `load_env()`：启动时用 `python-dotenv` 加载项目根 `.env`（若存在）。
- `class CasdoorConfig`：从环境变量读取上述配置；`enabled` 需 `CASDOOR_ENABLED=true` 且 `client_id/client_secret` 非空。
- `class CasdoorService`：
  - `get_discovery(force=False)`：GET `/.well-known/openid-configuration`，内存缓存（TTL 1h）。
  - `get_jwks()`：GET `jwks_uri`，缓存。
  - `create_state_cookie(next_path, remember_me, redirect_uri)`：
    - 生成 `state = secrets.token_urlsafe(24)`、`code_verifier = secrets.token_urlsafe(64)`，`code_challenge = base64url(sha256(verifier))`。
    - payload = `{state, code_verifier, next, remember_me, redirect_uri, ts}`；HMAC-SHA256 签名（`CASDOOR_STATE_SECRET`），base64url 编码，写入 HttpOnly + SameSite=Lax Cookie `casdoor_oauth_state`（生产 HTTPS 加 Secure），有效期 600s。
  - `build_authorize_url(state, code_challenge, redirect_uri)`：拼 `authorization_endpoint`，参数 `client_id / redirect_uri / response_type=code / scope / state / code_challenge / code_challenge_method=S256 / nonce`。
  - `verify_state_cookie(raw)`：校验签名、时间戳 ≤ 600s，返回 payload 或抛 `CasdoorError`。
  - `exchange_code(code, code_verifier, redirect_uri)`：POST `token_endpoint`，`grant_type=authorization_code` + `client_id` + `client_secret` + `code` + `redirect_uri` + `code_verifier`；校验 `access_token` 存在。
  - `validate_id_token(id_token, nonce)`：用 `authlib.jose.JsonWebKey.import_key_set(jwks)` + `jwt.decode` 校验 RS256 签名、`iss`（等于 discovery issuer）、`aud`（等于 client_id）、`exp`；如含 `nonce` 必须匹配；返回 claims。若 Casdoor 未返回 `id_token` 则抛错（token 响应必须含 `id_token`，scope 含 openid）。
  - `fetch_userinfo(access_token)`：GET `userinfo_endpoint`，Bearer 认证，返回 JSON。
  - `build_logout_url()`：`end_session_endpoint + ?redirect_uri=...`（可选）。
- `map_casdoor_user(db, claims, userinfo) -> User`：
  - 合并信息：`sub = claims.sub`；`casdoor_username = userinfo.get("name") or claims.get("preferred_username") or claims.get("name")`；`displayName`、`email`、`avatar`。
  - 查本地用户：先按 `User.casdoor_sub == sub`，再按 `User.username == casdoor_username`。
  - 不存在：创建本地用户（`username` 若不符合 `^[a-zA-Z0-9_一-鿿]{2,20}$` 则截断/加 `cd_` 前缀并确保唯一），`password_hash=hash_password(secrets.token_hex(32))`（随机不可用密码），`role = "super_admin" if (userinfo.get("isAdmin") or claims.get("isAdmin")) else "user"`，`casdoor_sub=sub`、`casdoor_username=...`，`is_active=True`。
  - 已存在：更新 `casdoor_sub`/`casdoor_username`、昵称、邮箱、头像；`role` 同步规则：Casdoor `isAdmin=true` → `super_admin`；否则若当前是 `super_admin` 且其来源为 Casdoor 管理端（`casdoor_sub` 非空）降级为 `user`，本地种子账号保留原角色（避免误降级）。文档中明确。
  - 禁用：`userinfo.isForbidden` 或 `claims.isForbidden` 或本地 `is_active=False` → 抛 `CasdoorForbidden`（403）。
  - 返回前更新 `last_login_at`、`last_login_ip`、`login_count`（由 API 层写入）。
- 异常：`CasdoorError`（配置/协议错误）、`CasdoorForbidden`。

### 2.3 `app/models.py`（修改）

- `User` 增加：
  ```python
  casdoor_sub = Column(String(64), nullable=True, unique=True, index=True, comment="Casdoor 用户 sub")
  casdoor_username = Column(String(100), nullable=True, comment="Casdoor 用户名")
  ```
- `migrate_user_wechat_columns` 的白名单 `allowed_columns` 增加：
  ```python
  "casdoor_sub": "VARCHAR(64)",
  "casdoor_username": "VARCHAR(100)",
  ```
  （启动时现有迁移会自动 `ALTER TABLE users ADD COLUMN`；唯一索引由查询兜底，不强制建索引避免老库冲突。）

### 2.4 `app/api/casdoor.py`（新增路由）

`router = APIRouter(prefix="/auth/casdoor", tags=["Casdoor统一登录"])`，在 `app/main.py` 以 `prefix="/api"` 挂载。

- `GET /api/auth/casdoor/status`（公开）：
  ```json
  {"enabled": true, "endpoint": "https://sso.yizhidao858.com", "login_url": "/api/auth/casdoor/login"}
  ```
  未配置时 `enabled=false`，不暴露 secret。
- `GET /api/auth/casdoor/login?next=/&remember_me=false`（公开）：
  - 校验 `next` 仅允许站内相对路径（以 `/` 开头且不以 `//` 开头），否则回退 `/`。
  - 生成 state cookie 与 authorize URL；`RedirectResponse(url, status_code=302)` 并 `Set-Cookie`。
- `GET /api/auth/casdoor/callback?code=&state=`（公开）：
  1. 读取并校验 `casdoor_oauth_state` Cookie（缺失/过期/state 不一致 → 302 到 `/login#casdoor_error=state_invalid`）。
  2. `exchange_code` → `validate_id_token` → `fetch_userinfo`。
  3. `map_casdoor_user(db, claims, userinfo)`；禁用用户 → 记录失败日志并 302 `#casdoor_error=account_disabled`。
  4. `create_session(db, user, remember_me, request)`（复用 `app/api/auth.py`，会使旧会话失效）。
  5. `log_login_attempt(db, user.username, True, ip, ua, "Casdoor统一登录")`。
  6. 清 Cookie，302 到前端：`{frontend_base}/login#casdoor_token=<token>&casdoor_next=<urlencoded next>`（token 放 fragment，不进入服务器访问日志）。
  7. 任何异常：记录日志，302 `/login#casdoor_error=<短错误码>`，不泄漏内部细节。
- `POST /api/auth/casdoor/logout`（可选）：清除当前本地会话并返回 `{"success": true, "logout_url": end_session_endpoint...}`。

### 2.5 `app/main.py`（修改）

```python
from app.api import ..., casdoor
...
app.include_router(casdoor.router, prefix="/api", tags=["casdoor"])
```

## 3. 前端（`web/frontend`）

### 3.1 `src/pages/Login.jsx`（修改）

- 顶部 `useEffect`：
  - 读取 `window.location.hash`：
    - `#casdoor_token=...&casdoor_next=...`：用 token 请求 `/api/auth/me`（`X-Session-Token`），成功后 `setSession(token, data, false)`，`window.history.replaceState(null, '', window.location.pathname)`，`navigate(casdoor_next || '/', {replace: true})`；失败设置 `loginError`。
    - `#casdoor_error=...`：映射为中文错误（`state_invalid` / `account_disabled` / `casdoor_failed`）显示。
- 挂载时请求 `GET /api/auth/casdoor/status`，`enabled=true` 时在「其他方式」区域增加主按钮：
  ```jsx
  <Button icon={<SafetyCertificateOutlined />} onClick={() => {
    window.location.href = `/api/auth/casdoor/login?next=${encodeURIComponent('/')}&remember_me=${rememberMe}`;
  }}>使用统一身份认证登录</Button>
  ```
- 保留本地账号登录 / 注册 / 微信扫码不变。

### 3.2 `src/services/api.js`（可选）
无需改动；登录跳转使用浏览器整页跳转。

## 4. 测试与验收

### 4.1 单元测试（新增 `app/tests/test_casdoor.py`，提交）

用 `pytest` + `httpx.MockTransport` / monkeypatch，覆盖：

```bash
.venv/bin/python -m pytest app/tests/test_casdoor.py -q
```

用例：
1. `status`：未配置 `enabled=false`；配置后 `enabled=true` 且无 secret。
2. `login`：302 到 authorize，参数含 `response_type=code`、`code_challenge_method=S256`、`state`，Cookie 含 `casdoor_oauth_state`；`next=https://evil.com` 回退 `/`。
3. `callback`：mock discovery/token/userinfo（自签 RSA + authlib JWT 生成 id_token）：
   - 成功创建新用户 `user` 角色并返回 302 `#casdoor_token=...`；用该 token 调 `/api/auth/me` 返回对应用户。
   - `isAdmin=true` 创建/同步为 `super_admin`。
   - `state` 不匹配 → `#casdoor_error=state_invalid`。
   - `isForbidden=true` / 本地禁用 → `#casdoor_error=account_disabled`。
   - 已存在同名本地用户 `admin` 登录成功并关联 `casdoor_sub`，不重复建号。
   - 无效 id_token 签名 / `aud` 不匹配 → 拒绝。

### 4.2 真实 Casdoor 联调脚本（新增 `scripts/casdoor_live_test.py`，提交但凭据走环境变量）

流程（纯 httpx，无需浏览器）：

```bash
read -r -p "Casdoor admin username: " CASDOOR_ADMIN_USER
read -r -s -p "Casdoor admin password: " CASDOOR_ADMIN_PASSWORD; echo
export CASDOOR_ADMIN_USER CASDOOR_ADMIN_PASSWORD
.venv/bin/python scripts/casdoor_live_test.py
unset CASDOOR_ADMIN_PASSWORD
```

脚本步骤：
1. `POST /api/login`（`type=login`，application=app-built-in, organization=built-in）取 `casdoor_session_id` Cookie。
2. 调 `CasdoorService` 生成 authorize URL（redirect_uri 使用 `.env` 的 `CASDOOR_REDIRECT_URI`）。
3. 带 Cookie `GET authorize`（`follow_redirects=False`），断言 302 Location 含 `code=` 且回跳 `CASDOOR_REDIRECT_URI`。
4. 提取 `code`，调用 `service.exchange_code`、`validate_id_token`、`fetch_userinfo`，断言：
   - `claims.sub == userinfo.id`；`userinfo.name == "admin"`；`userinfo.isAdmin is True`。
5. 调用 `map_casdoor_user`（临时/真实 DB 测试事务回滚），断言本地用户角色为 `super_admin`、`casdoor_sub` 已写入。
6. 打印 `LIVE TEST OK`。

### 4.3 端到端（真实服务 + 真实 Casdoor 页面）

```bash
# 终端 A：启动后端
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# 终端 B：验证路由与状态
curl -sS http://127.0.0.1:8000/api/auth/casdoor/status | python3 -m json.tool
# 期望 enabled=true

# 终端 C：浏览器打开登录页，点击「使用统一身份认证登录」
#   1) 跳转 https://sso.yizhidao858.com/login/oauth/authorize?... 
#   2) 使用 Casdoor 账号 admin 登录（测试密码由用户提供，不写入代码）
#   3) 回跳 http://localhost:8000/api/auth/casdoor/callback?code=...&state=...
#   4) 再 302 到 http://localhost:5173/login#casdoor_token=...
#   5) 前端自动 setSession 并进入首页；右上角显示 admin / 超级管理员
curl -sS http://127.0.0.1:8000/api/auth/me -H "X-Session-Token: <token>" | python3 -m json.tool
```

自动断言（cookie jar 模拟已登录 Casdoor，无需浏览器）：

```bash
.venv/bin/python scripts/casdoor_e2e_http.py
# 输出 E2E OK: username=admin role=super_admin
```

## 5. 安全与回滚

- 不在仓库/文档/日志中写入 `CASDOOR_CLIENT_SECRET`、`CASDOOR_ADMIN_PASSWORD`、真实测试密码；`.env` 已在 `.gitignore`。
- 校验：state Cookie HMAC + TTL、PKCE S256、id_token 签名/iss/aud/exp/nonce、`next` 防开放重定向、Cookie HttpOnly/SameSite=Lax（生产 HTTPS 加 Secure）。
- 仅当 `CASDOOR_ENABLED=true` 且凭证齐全时启用；否则 `/status` 返回 `enabled=false`，登录页不显示按钮，本地登录不受影响。
- 回滚：移除 `app/api/casdoor.py`、`app/services/casdoor_service.py` 及 `main.py` 挂载、前端按钮即可；数据库新增列可保留（nullable）。

## 6. 交付物清单

| 类型 | 路径 |
|------|------|
| 新增 | `scripts/casdoor_provision.py` |
| 新增 | `app/services/casdoor_service.py` |
| 新增 | `app/api/casdoor.py` |
| 新增 | `app/tests/test_casdoor.py` |
| 新增 | `scripts/casdoor_live_test.py`、`scripts/casdoor_e2e_http.py` |
| 新增 | `.env.example` |
| 修改 | `app/models.py`（User 两列 + 迁移白名单） |
| 修改 | `app/main.py`（挂载路由） |
| 修改 | `web/frontend/src/pages/Login.jsx`（按钮 + 回调处理） |
| 本地不提交 | `.env`（由 `casdoor_provision.py` 生成） |
