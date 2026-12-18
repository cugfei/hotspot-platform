# 无头环境扫码授权指南

## 问题描述

we-mp-rss 在无 GUI 的服务器（VM）上运行时，微信公众号授权管理页面存在两个问题：

1. **二维码不出来或一直转圈**：由于 Playwright WebKit 浏览器未安装，点击"扫码授权"后后台启动浏览器的线程失败，二维码文件写不出来，前端死循环轮询。
2. **Token 过期后无法刷新**：没有可视化浏览器用于扫码，无法完成微信公众平台的二维码登录。

## 修复内容

本次修复包含两部分（记录在 `docs/AI_AGENT_ANALYSIS.md` 之外本次新增的修复）：

| 修改 | 文件 | 说明 |
|------|------|------|
| 安装 Playwright WebKit | `playwright install webkit` | 后台 QR 码截图依赖 Playwright WebKit 浏览器 |
| 新增无头 Token 注入端点 | `apis/auth.py:455-522` | `POST /api/v1/wx/auth/login-with-token`，接收 token+cookies 直接持久化 |
| 新增 CLI 工具 | `tools/headless_wx_login.py` | 命令行交互/一键式注入工具 |
| 修复路由匹配 | — (回滚确认) | `API_BASE=/api/v1/wx`，原 `prefix=/auth` 正确，无需修改 |

## 扫码授权操作步骤

### 方案 A：SSH 端口转发 + 本地浏览器扫码（推荐）

这是最流畅的方式——将 VM 上的 Web 管理页面映射到本地浏览器：

```bash
# 在本地电脑执行（将 VM 的 8001 端口映射到本地 8001）
ssh -L 8001:127.0.0.1:8001 user@your-server-ip
```

然后在本地浏览器打开 `http://127.0.0.1:8001/`，点击 **授权管理 → 扫码授权**，用微信扫码完成登录。

### 方案 B：纯命令行注入 token（无浏览器环境）

如果 SSH 端口转发不便，可以用此方法。

#### 步骤 1：在本地浏览器获取微信 token

1. **在任意有浏览器的电脑上**打开 `https://mp.weixin.qq.com` 并用微信扫码登录
2. 登录成功后，从 URL 地址栏中复制 `token=` 后面的参数值（例如 `token=1234567890`）
3. 按 F12 打开开发者工具 → **Application** → **Cookies** → `https://mp.weixin.qq.com`
4. 右键任意 Cookie → **Copy All**（复制所有 Cookie 字符串）

#### 步骤 2：注入到服务器

**方式一：使用 CLI 工具（推荐）**

```bash
# 交互模式（会提示输入各项）
cd /home/ceshi/testplatv1/we-mp-rss
python tools/headless_wx_login.py

# 或一行命令模式
python tools/headless_wx_login.py \
  --token YOUR_TOKEN \
  --cookies "x-weixin-uin=abc; x-weixin-sid=def; ..."
```

**方式二：直接使用 curl**

```bash
# 1. 先获取管理员 JWT
JWT=$(curl -s -X POST http://127.0.0.1:8001/api/v1/wx/auth/login \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "username=admin&password=admin@123" \
  | python3 -c "import sys,json;print(json.load(sys.stdin)['data']['access_token'])")

# 2. 注入微信 Token
curl -X POST http://127.0.0.1:8001/api/v1/wx/auth/login-with-token \
  -H "Authorization: Bearer $JWT" \
  -H "Content-Type: application/json" \
  -d '{
    "token": "YOUR_TOKEN_FROM_URL",
    "cookies": "cookie_name1=value1; cookie_name2=value2; ..."
  }'
```

#### 步骤 3：验证

```bash
# 查询 Token 状态
curl -s http://127.0.0.1:8001/api/v1/wx/auth/qr/status \
  -H "Authorization: Bearer $JWT"
```

返回 `{"login_status":true,"qr_code":false}` 表示登录成功，token 已生效。

## API 参考

### `GET /api/v1/wx/auth/qr/code`

获取二维码（需要 Bearer JWT）

### `GET /api/v1/wx/auth/qr/status`

查询登录状态：
- `login_status`: true=已登录, false=未登录
- `qr_code`: true=二维码文件已生成

### `POST /api/v1/wx/auth/login-with-token`

无头环境注入微信授权 Token（需要 Bearer JWT）

**请求体：**
```json
{
  "token": "从 mp.weixin.qq.com 获取的 token",
  "cookies": "从浏览器 Cookies 面板复制的字符串"
}
```

**响应示例：**
```json
{
  "code": 0,
  "message": "微信 Token 注入成功",
  "data": {
    "token_activated": true,
    "token": "1234567890",
    "expiry_time": "2026-08-15 08:28:38",
    "remaining_seconds": 2592000,
    "account_name": "公众号名称"
  }
}
```

## 常见问题

**Q: Token 多久过期一次？**
A: 微信公众平台 token 有效期约 30 天（取决于微信侧策略）。过期后需要重新扫码或注入。

**Q: CLI 工具提示"注入失败"怎么办？**
A: 通常是因为从浏览器复制的 token 或 cookies 已过期（关闭浏览器后 cookies 可能失效）。请重新打开 `https://mp.weixin.qq.com` 并登录后立即提取。

**Q: 能否自动检测 token 是否过期？**
A: 可以调用 `/api/v1/wx/auth/qr/status` 端点，`login_status: false` 表示 token 已失效。
