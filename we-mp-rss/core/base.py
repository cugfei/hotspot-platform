import requests
from core.ver import *
try:
    # 加超时，避免无外网/被墙时阻塞整个后端启动（扫描授权接口等依赖 import 链）
    response = requests.get(
        'https://api.github.com/repos/rachelos/we-mp-rss/releases/latest',
        timeout=5,
    )
    response.raise_for_status()  # 检查请求是否成功
    data = response.json()
    LATEST_VERSION = data.get('tag_name', '').replace('v', '')
except requests.RequestException as e:
    print(f"Failed to fetch latest version: {e}")
    LATEST_VERSION = ''
except ValueError as e:
    print(f"Failed to parse JSON response: {e}")
    LATEST_VERSION = ''

#API接口前缀
API_BASE = "/api/v1/wx"

#工作目录
WORK_DIR="./work"

#静态文件目录
STATIC_DIR="./static"