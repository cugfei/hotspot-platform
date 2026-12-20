import json
import logging
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from fastapi import APIRouter, HTTPException, Query, Request, Depends

from app.core.permission import require_superuser
from app.core.redaction import mask_sensitive_data, merge_masked_secrets
from app.core.agent_config import (
    clear_agent_config_cache,
    get_agent_name,
    get_agent_description,
    get_agent_role,
    get_agent_welcome_message,
    get_agent_example_questions,
    get_available_quick_actions,
    precheck_quick_actions_kb,
)
from app.core.ai_config import clear_ai_config_cache

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/config", tags=["系统配置"])

_BACKUP_FILENAME_RE = re.compile(r"^config_\d{8}_\d{6}\.yaml\.bak$")


async def _require_superuser_403(request: Request):
    """仅超级管理员可访问；匿名与无权限统一返回 403（鉴权仍交由 require_superuser）。"""
    try:
        await require_superuser()(request)
    except HTTPException as exc:
        if exc.status_code == 401:
            raise HTTPException(status_code=403, detail="此功能仅限超级管理员使用")
        raise


def _get_config_path() -> Path:
    # 方法1: 使用相对于项目根目录的路径
    project_root = Path(__file__).parent.parent.parent
    config_path = project_root / "trendRadar" / "config" / "config.yaml"

    # 如果路径不存在，尝试备选路径
    if not config_path.exists():
        # 备选1: 当前工作目录下的相对路径
        alt_path = Path("trendRadar/config/config.yaml")
        if alt_path.exists():
            return alt_path.resolve()

        # 备选2: 环境变量指定
        env_path = os.environ.get("TRENDRADAR_CONFIG")
        if env_path:
            return Path(env_path)

    return config_path


def _get_backup_dir() -> Path:
    config_path = _get_config_path()
    backup_dir = config_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    return backup_dir


@router.get("", dependencies=[Depends(require_superuser())])
async def get_config():
    """读取完整 config.yaml 内容（仅超级管理员，密钥字段已脱敏）"""
    try:
        config_path = _get_config_path()
        if not config_path.exists():
            raise HTTPException(status_code=404, detail="config.yaml 不存在")

        with open(config_path, 'r', encoding='utf-8') as f:
            content = f.read()

        config = yaml.safe_load(content) or {}
        masked_config = mask_sensitive_data(config)
        masked_raw = yaml.safe_dump(
            masked_config,
            allow_unicode=True,
            default_flow_style=False,
            sort_keys=False,
        )

        return {
            "success": True,
            "data": {
                "raw": masked_raw,
                "parsed": masked_config,
                "modules": list(masked_config.keys()),
                "modified_time": datetime.fromtimestamp(
                    config_path.stat().st_mtime
                ).isoformat(),
            },
        }
    except HTTPException:
        raise
    except Exception:
        logger.exception("读取配置失败")
        raise HTTPException(status_code=500, detail="读取配置失败，请稍后重试")


@router.get("/module", dependencies=[Depends(require_superuser())])
async def get_config_module(
    module: str = Query(..., description="模块名称，如 platforms/rss/schedule/ai/agent 等"),
    request: Request = None,
):
    """读取指定模块的配置（仅超级管理员可读，密钥字段已脱敏）"""
    try:
        config_path = _get_config_path()
        with open(config_path, 'r', encoding='utf-8') as f:
            config = yaml.safe_load(f) or {}

        if module not in config:
            raise HTTPException(
                status_code=404,
                detail=f"模块 '{module}' 不存在，可用模块: {list(config.keys())}"
            )

        value = mask_sensitive_data(config[module])
        return {"success": True, "data": { "module": module, "value": value }}
    except HTTPException:
        raise
    except Exception:
        logger.exception("读取配置模块失败")
        raise HTTPException(status_code=500, detail="读取模块失败，请稍后重试")


@router.get("/agent/public")
async def get_agent_public():
    """公开端点：返回智能体（广电采编助手）对外安全字段，无需登录。

    绝不返回 system_prompt / writing_guide / intent_classifier_prompt / kb_prompt。
    """
    try:
        avail = get_available_quick_actions()
        # KB 检索预检：对依赖知识库的问题用真实检索验证能否召回相关度达标
        # 的内容，不达标的问题自动隐藏，杜绝「官方推荐的问题自己答不上来」。
        # 预检异常时内部按放行处理，不影响首屏推荐可用性。
        avail["actions"] = await precheck_quick_actions_kb(avail.get("actions") or [])
        return {
            "success": True,
            "data": {
                "name": get_agent_name(),
                "description": get_agent_description(),
                "role": get_agent_role(),
                "welcome_message": get_agent_welcome_message(),
                "example_questions": get_agent_example_questions(),
                # 快捷问答：已按各数据源真实可用性 + KB 检索预检过滤，
                # 前端直接渲染即可，无需再关心信源是否存在。
                "actions": avail["actions"],
                "data_status": avail["data_status"],
            },
        }
    except Exception:
        logger.exception("读取智能体公开配置失败")
        raise HTTPException(status_code=500, detail="读取智能体公开配置失败，请稍后重试")


@router.put("/module", dependencies=[Depends(_require_superuser_403)])
async def update_config_module(
    module: str = Query(..., description="模块名称"),
    value: Dict[str, Any] = None,
):
    """更新指定模块的配置（合并写入，仅超级管理员；写盘前自动备份）"""
    try:
        config_path = _get_config_path()
        with open(config_path, 'r', encoding='utf-8') as f:
            content = f.read()
            config = yaml.safe_load(content) or {}

        if value is None:
            raise HTTPException(status_code=400, detail="请求体不能为空")

        # 解包前端传来的 {value: actualData} 结构
        actual_value = value.get("value") if "value" in value else value

        old_value = config.get(module)
        # 前端读取时密钥已被脱敏为 ***，保存时保留磁盘上的真实密钥，避免覆盖丢失
        merged_value = merge_masked_secrets(actual_value, old_value)
        config[module] = merged_value

        # 写盘前自动备份（仿 save_config 的做法，仅超级管理员可触发）
        backup_dir = _get_backup_dir()
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        shutil.copy2(config_path, backup_dir / f"config_{ts}.yaml.bak")

        with open(config_path, 'w', encoding='utf-8') as f:
            yaml.dump(config, f, allow_unicode=True, default_flow_style=False, sort_keys=False)

        # 配置热更新：清除相关缓存，使新提示词即时生效
        if module == "agent":
            clear_agent_config_cache()
        elif module == "ai":
            clear_ai_config_cache()

        return {
            "success": True,
            "message": f"模块 [{module}] 已更新",
            "data": {
                "module": module,
                "old_value": mask_sensitive_data(old_value),
                "new_value": mask_sensitive_data(merged_value),
            },
        }
    except HTTPException:
        raise
    except Exception:
        logger.exception("更新配置模块失败")
        raise HTTPException(status_code=500, detail="更新模块失败，请稍后重试")


@router.put("", dependencies=[Depends(require_superuser())])
async def save_config(
    request: Request,
    content: Optional[str] = None,
    create_backup: bool = True,
):
    """
    保存完整 config.yaml
    - content: 原始 YAML 文本（优先使用，支持 query 或 JSON body {"content": ...}）
    - parsed: 解析后的字典（支持 JSON body {"parsed": {...}} 或直接传字典）
    - create_backup: 是否创建备份
    """
    try:
        config_path = _get_config_path()

        if not config_path.exists():
            raise HTTPException(status_code=404, detail="config.yaml 不存在")

        parsed: Optional[Dict[str, Any]] = None
        raw_body = await request.body()
        if raw_body:
            try:
                body = json.loads(raw_body)
            except (ValueError, UnicodeDecodeError):
                body = None
            if isinstance(body, dict):
                if content is None and isinstance(body.get("content"), str):
                    content = body["content"]
                if isinstance(body.get("parsed"), dict):
                    parsed = body["parsed"]
                elif "content" not in body and "parsed" not in body:
                    parsed = body

        if create_backup:
            backup_dir = _get_backup_dir()
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = backup_dir / f"config_{ts}.yaml.bak"
            shutil.copy2(config_path, backup_path)

        if content is None and parsed is None:
            raise HTTPException(status_code=400, detail="需要提供 content 或 parsed 参数")

        # 读取磁盘现有配置，保存时把脱敏占位符 *** 还原为真实密钥
        with open(config_path, 'r', encoding='utf-8') as f:
            existing_config = yaml.safe_load(f) or {}

        if content is not None:
            incoming_config = yaml.safe_load(content) or {}
        else:
            incoming_config = parsed

        merged_config = merge_masked_secrets(incoming_config, existing_config)
        with open(config_path, 'w', encoding='utf-8') as f:
            yaml.dump(
                merged_config, f,
                allow_unicode=True,
                default_flow_style=False,
                sort_keys=False,
            )

        return {
            "success": True,
            "message": "配置已保存",
            "data": {
                "backup_created": create_backup,
                "backup_file": f"config_{ts}.yaml.bak" if create_backup else None,
            },
        }
    except HTTPException:
        raise
    except Exception:
        logger.exception("保存配置失败")
        raise HTTPException(status_code=500, detail="保存配置失败，请稍后重试")


@router.get("/backups", dependencies=[Depends(require_superuser())])
async def list_backups():
    """列出配置备份文件"""
    try:
        backup_dir = _get_backup_dir()
        backups = []
        for f in sorted(backup_dir.glob("config_*.yaml.bak"), reverse=True):
            stat = f.stat()
            backups.append({
                "filename": f.name,
                "size": stat.st_size,
                "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
            })
        return {"success": True, "data": {"backups": backups, "count": len(backups)}}
    except Exception:
        logger.exception("列出配置备份失败")
        raise HTTPException(status_code=500, detail="列出备份失败，请稍后重试")


@router.post("/restore", dependencies=[Depends(require_superuser())])
async def restore_backup(filename: str = Query(..., description="备份文件名")):
    """从备份恢复配置（仅超级管理员；严格校验备份文件名与目录边界）"""
    try:
        if not isinstance(filename, str) or not _BACKUP_FILENAME_RE.fullmatch(filename):
            raise HTTPException(status_code=400, detail="非法的备份文件名")

        backup_dir = _get_backup_dir().resolve()
        config_path = _get_config_path()
        backup_path = (backup_dir / filename).resolve()
        if not backup_path.is_relative_to(backup_dir):
            raise HTTPException(status_code=400, detail="非法的备份文件路径")

        if not backup_path.exists() or not backup_path.is_file():
            raise HTTPException(status_code=404, detail=f"备份文件不存在: {filename}")

        shutil.copy2(backup_path, config_path)
        return {"success": True, "message": f"已从备份 {filename} 恢复配置"}
    except HTTPException:
        raise
    except Exception:
        logger.exception("恢复配置备份失败")
        raise HTTPException(status_code=500, detail="恢复失败，请稍后重试")


@router.get("/schema", dependencies=[Depends(require_superuser())])
async def get_config_schema():
    """返回 config.yaml 的结构化 schema（用于前端表单生成）"""
    schema = {
        "app": {
            "title": "基础设置",
            "icon": "SettingOutlined",
            "fields": [
                {"key": "timezone", "label": "时区", "type": "select",
                 "options": ["Asia/Shanghai", "America/New_York", "Europe/London"],
                 "description": "影响所有时间显示和调度判断"},
                {"key": "show_version_update", "label": "显示版本更新提示", "type": "switch"},
            ],
        },
        "schedule": {
            "title": "调度系统",
            "icon": "ScheduleOutlined",
            "fields": [
                {"key": "enabled", "label": "启用调度系统", "type": "switch"},
                {"key": "preset", "label": "预设模板", "type": "select",
                 "options": [
                     ("always_on", "全天候"),
                     ("morning_evening", "全天推送+晚间汇总(推荐)"),
                     ("office_hours", "工作日三段式"),
                     ("night_owl", "午后速览+深夜汇总"),
                     ("custom", "完全自定义"),
                 ]},
            ],
        },
        "platforms": {
            "title": "热榜平台",
            "icon": "CloudServerOutlined",
            "type": "complex",
            "description": "管理热榜数据源平台的启停状态",
        },
        "rss": {
            "title": "RSS 订阅",
            "icon": "LinkOutlined",
            "type": "complex",
            "description": "管理 RSS 数据源订阅",
        },
        "report": {
            "title": "报告模式",
            "icon": "FileTextOutlined",
            "fields": [
                {"key": "mode", "label": "模式", "type": "select",
                 "options": [("daily", "每日"), ("current", "当前"), ("incremental", "增量")]},
                {"key": "display_mode", "label": "展示模式", "type": "select",
                 "options": [("keyword", "按关键词"), ("platform", "按平台")]},
                {"key": "rank_threshold", "label": "排名阈值", "type": "number", "min": 1, "max": 50},
                {"key": "sort_by_position_first", "label": "按排名优先排序", "type": "switch"},
            ],
        },
        "filter": {
            "title": "筛选策略",
            "icon": "FilterOutlined",
            "fields": [
                {"key": "method", "label": "筛选方法", "type": "select",
                 "options": [("keyword", "关键词匹配"), ("ai", "AI智能分类")]},
                {"key": "priority_sort_enabled", "label": "按标签优先级排序", "type": "switch"},
            ],
        },
        "ai_filter": {
            "title": "AI 筛选参数",
            "icon": "RobotOutlined",
            "fields": [
                {"key": "batch_size", "label": "每批处理数量", "type": "number", "min": 10, "max": 1000},
                {"key": "batch_interval", "label": "分批间隔(秒)", "type": "number", "min": 1, "max": 60},
                {"key": "min_score", "label": "最低分数阈值", "type": "number", "min": 0.0, "max": 1.0, "step": 0.1},
                {"key": "reclassify_threshold", "label": "重分类阈值", "type": "number", "min": 0.0, "max": 1.0, "step": 0.1},
            ],
        },
        "display": {
            "title": "推送内容控制",
            "icon": "EyeOutlined",
            "type": "complex",
        },
        "notification": {
            "title": "推送通知",
            "icon": "BellOutlined",
            "type": "complex",
            "description": "配置各类通知渠道的 webhook 和参数",
        },
        "storage": {
            "title": "存储配置",
            "icon": "DatabaseOutlined",
            "type": "complex",
        },
        "ai": {
            "title": "AI 模型",
            "icon": "ApiOutlined",
            "fields": [
                {"key": "model", "label": "模型名称", "type": "input"},
                {"key": "api_base", "label": "API 地址", "type": "input"},
                {"key": "api_key", "label": "API Key", "type": "password"},
                {"key": "timeout", "label": "超时时间(秒)", "type": "number", "min": 10, "max": 600},
                {"key": "temperature", "label": "Temperature", "type": "number", "min": 0.0, "max": 2.0, "step": 0.1},
                {"key": "max_tokens", "label": "最大 Token 数", "type": "number", "min": 100, "max": 32000},
            ],
        },
        "ai_analysis": {
            "title": "AI 分析功能",
            "icon": "ExperimentOutlined",
            "fields": [
                {"key": "enabled", "label": "启用 AI 分析", "type": "switch"},
                {"key": "language", "label": "分析语言", "type": "select",
                 "options": ["Chinese", "English"]},
                {"key": "mode", "label": "分析模式", "type": "select",
                 "options": [("follow_report", "跟随报告"), ("standalone", "独立分析")]},
                {"key": "max_news_for_analysis", "label": "最大分析新闻数", "type": "number", "min": 10, "max": 500},
            ],
        },
        "ai_translation": {
            "title": "AI 翻译功能",
            "icon": "TranslationOutlined",
            "fields": [
                {"key": "enabled", "label": "启用 AI 翻译", "type": "switch"},
                {"key": "language", "label": "目标语言", "type": "input"},
            ],
        },
        "advanced": {
            "title": "高级设置",
            "icon": "ToolOutlined",
            "fields": [
                {"key": "debug", "label": "调试模式", "type": "switch"},
                {"key": "crawler.request_interval", "label": "爬虫请求间隔(ms)", "type": "number", "min": 100, "max": 10000},
                {"key": "crawler.use_proxy", "label": "使用代理", "type": "switch"},
            ],
        },
        "wechat": {
            "title": "微信扫码登录",
            "icon": "WechatOutlined",
            "fields": [
                {"key": "enabled", "label": "启用微信登录", "type": "switch",
                 "description": "关闭时前端不显示微信登录入口；开启且填写 AppID 后走真实扫码"},
                {"key": "mock_mode", "label": "Mock 模式(免 AppID 联调)", "type": "switch",
                 "description": "默认关闭；仅开发环境显式设置 WECHAT_LOGIN_MOCK_MODE=true 时生效"},
                {"key": "appid", "label": "微信开放平台 AppID", "type": "input"},
                {"key": "secret", "label": "AppSecret", "type": "password"},
                {"key": "redirect_uri", "label": "回调地址", "type": "input",
                 "description": "留空则自动用当前域名 /api/wechat-login/qr/callback"},
            ],
        },
    }
    return {"success": True, "data": {"modules": schema}}
