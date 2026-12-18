"""
无头环境微信 Token 注入工具

在无 GUI 的服务器上，用于将在本地浏览器中登录 mp.weixin.qq.com 后
获取的 token 和 cookies 注入到 we-mp-rss 服务中。

用法：
    # 交互模式
    python tools/headless_wx_login.py

    # 一行命令模式（参数内联）
    python tools/headless_wx_login.py --token TOKEN_VALUE --cookies "cookies字符串"

    # 从文件读取
    python tools/headless_wx_login.py --token-file token.txt --cookies-file cookies.txt

前置条件：
    1. we-mp-rss 服务已在运行（需要管理员 JWT token 调用 API）
    2. 管理员默认账号：admin / admin@123（可通过 --admin-user 指定）
"""

import argparse
import os
import sys
import json
from typing import Optional

try:
    import requests
except ImportError:
    print("错误: 需要 requests 库 (pip install requests)")
    sys.exit(1)


def get_jwt(base_url: str, username: str, password: str) -> Optional[str]:
    """通过用户名密码获取管理员 JWT token"""
    login_url = f"{base_url.rstrip('/')}/auth/login"
    resp = requests.post(
        login_url,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data={"username": username, "password": password},
        timeout=10,
    )
    if resp.status_code != 200:
        print(f"登录失败: HTTP {resp.status_code}")
        print(f"响应: {resp.text[:200]}")
        return None
    body = resp.json()
    return body.get("data", {}).get("access_token")


def inject_token(base_url: str, jwt: str, token: str, cookies: str) -> bool:
    """调用 /login-with-token 注入微信 token"""
    api_url = f"{base_url.rstrip('/')}/auth/login-with-token"
    resp = requests.post(
        api_url,
        headers={
            "Authorization": f"Bearer {jwt}",
            "Content-Type": "application/json",
        },
        json={"token": token, "cookies": cookies},
        timeout=30,
    )
    if resp.status_code != 200:
        print(f"注入失败: HTTP {resp.status_code}")
        print(f"响应: {resp.text[:300]}")
        return False
    result = resp.json()
    data = result.get("data", {})
    print("\n" + "=" * 50)
    print("  ✅ 微信 Token 注入成功！")
    print(f"  公众号: {data.get('account_name', 'N/A')}")
    print(f"  Token:  {data.get('token', token)}")
    print(f"  到期时间: {data.get('expiry_time', 'N/A')}")
    print(f"  剩余秒数: {data.get('remaining_seconds', 'N/A')}")
    print("=" * 50)
    return True


def prompt_input(prompt_text: str, default: str = "") -> str:
    """带提示的输入"""
    if default:
        val = input(f"{prompt_text} [{default}]: ").strip()
        return val if val else default
    return input(f"{prompt_text}: ").strip()


def get_cookies_string_from_browser_instructions() -> str:
    """打印如何从浏览器获取 cookies 的引导"""
    print("\n" + "!" * 60)
    print("  从浏览器获取 cookies 的方法：")
    print("  1. 在本地电脑浏览器（任何有微信登录环境的电脑）")
    print("     打开 https://mp.weixin.qq.com 并扫码登录")
    print("  2. 按 F12 打开开发者工具 → Application → Cookies")
    print("  3. 右键任意 Cookie → Copy All → 粘贴到此终端")
    print("  4. 或提取 URL 中的 token 参数 (token=XXXXX)")
    print("!" * 60)
    return ""


def main():
    parser = argparse.ArgumentParser(
        description="无头环境微信 Token 注入工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--url", default=os.getenv("WERSS_URL", "http://127.0.0.1:8001/api/v1"),
                        help="we-mp-rss 服务地址 (默认: http://127.0.0.1:8001/api/v1, 或环境变量 WERSS_URL)")
    parser.add_argument("--admin-user", default=os.getenv("WERSS_ADMIN_USER", "admin"),
                        help="管理员用户名 (默认: admin, 或环境变量 WERSS_ADMIN_USER)")
    parser.add_argument("--admin-pass", default=os.getenv("WERSS_ADMIN_PASS", ""),
                        help="管理员密码 (默认: 交互输入, 或环境变量 WERSS_ADMIN_PASS)")
    parser.add_argument("--token", default="", help="微信 token 值")
    parser.add_argument("--cookies", default="", help="微信 cookie 字符串")
    parser.add_argument("--token-file", default="",
                        help="从文件读取 token")
    parser.add_argument("--cookies-file", default="",
                        help="从文件读取 cookies")

    args = parser.parse_args()
    base_url = args.url.rstrip("/")
    token = args.token
    cookies = args.cookies

    # 从文件读取
    if args.token_file:
        if not os.path.exists(args.token_file):
            print(f"错误: token 文件不存在: {args.token_file}")
            sys.exit(1)
        with open(args.token_file, "r", encoding="utf-8") as f:
            token = f.read().strip()

    if args.cookies_file:
        if not os.path.exists(args.cookies_file):
            print(f"错误: cookies 文件不存在: {args.cookies_file}")
            sys.exit(1)
        with open(args.cookies_file, "r", encoding="utf-8") as f:
            cookies = f.read().strip()

    # 交互模式获取 token 和 cookies
    if not token:
        get_cookies_string_from_browser_instructions()
        token = prompt_input("\n请输入微信 token (URL中的 token= 参数值)")
    if not cookies:
        cookies = prompt_input("请输入 cookie 字符串 (右键 Copy All 粘贴)")

    if not token:
        print("错误: token 不能为空")
        sys.exit(1)

    # 获取管理员密码
    admin_pass = args.admin_pass
    if not admin_pass:
        admin_pass = prompt_input("管理员密码", "admin@123")

    print(f"\n连接服务: {base_url}")
    print(f"管理员:   {args.admin_user}")
    print("正在获取 JWT token ...")

    jwt = get_jwt(base_url, args.admin_user, admin_pass)
    if not jwt:
        print("无法获取管理员 JWT token，请检查用户名密码或服务状态")
        sys.exit(1)

    print(f"JWT 获取成功 ({jwt[:20]}...{jwt[-10:]})")
    print("正在注入微信 token ...")

    if not inject_token(base_url, jwt, token, cookies):
        print("\n提示: 如果 token/cookies 已过期，请重新在浏览器登录 mp.weixin.qq.com 获取")
        sys.exit(1)


if __name__ == "__main__":
    main()
