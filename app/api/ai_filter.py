# coding=utf-8
"""
AI 筛选 API（复用 trendRadar 的 AIFilter 三阶段逻辑）

阶段 A：从兴趣描述提取结构化标签（按兴趣内容 hash 缓存，避免重复消耗大模型）
阶段 B：对热榜标题按标签批量分类（每条新闻仅保留最高分标签）
响应结构统一为 {success, data, message}，与 keywords/config 接口保持一致。
"""

import asyncio
import hashlib
import json
import logging
import hmac
import os
import re
import shutil
import httpx
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import yaml
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.core.ai_config import get_ai_config
from app.core.permission import get_current_user, require_superuser
from trendradar.ai.filter import AIFilter

logger = logging.getLogger("ai_filter")

router = APIRouter(prefix="/ai-filter", tags=["AI 筛选"])

# ============ 路径解析 ============
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent  # /home/ceshi/testplatv1
CONFIG_DIR = PROJECT_ROOT / "trendRadar" / "config"
GENERAL_PATH = CONFIG_DIR / "ai_interests_general.txt"  # 通用模板（只读，不被个人覆盖）
CUSTOM_AI_DIR = CONFIG_DIR / "custom" / "ai"            # 每用户兴趣文件目录
CONFIG_YAML_PATH = CONFIG_DIR / "config.yaml"
DATA_DIR = Path(__file__).resolve().parent.parent / "data"  # app/data
CACHE_PATH = DATA_DIR / "ai_filter_cache.json"

# ============ 通用模板默认内容（部署兜底） ============
# 内嵌一份与 trendRadar/config/ai_interests_general.txt 同义的默认内容。
# 若部署后 GENERAL_PATH 文件缺失（例如旧部署/只打包未上传），模块加载时自动
# 用此默认内容创建文件，保证前端「通用模板」视图始终有内容可读。
_DEFAULT_GENERAL_TEMPLATE = """\
# ═══════════════════════════════════════════════════════════════
#              TrendRadar AI 兴趣描述文件（通用模板）
#                           Version: 1.0.0
# ═══════════════════════════════════════════════════════════════
# 适用人群：记者 / 编辑 / 新闻编导 / AI 与互联网从业者
# 用自然语言描述你关注的话题，AI 会自动提取标签并对新闻分类。
# 本文件为通用模板，可按需增删改；复制为个人文件后单独维护。
#
# 下面是我要关注的内容：
# 重要性排序说明：从上到下优先级递减，越靠前越重要。
# 若一条新闻可能匹配多个方向，请优先归入更靠前的方向。

1. 时政与公共政策：关注重大政策发布、政务动态、法律法规变化与治理议题。
2. 国际与地缘政治：关注国际关系、外交、地缘冲突、经贸与科技博弈。
3. 财经与资本市场：关注宏观数据、货币政策、股市汇市、上市公司与监管动向。
4. 科技公司与互联网：关注头部科技/互联网企业的战略、产品、组织调整、资本动作与平台生态。
5. 人工智能与大模型：关注大模型/AI 产品能力演进、开源闭源策略、行业落地与生态竞争。
6. 智能终端与消费电子：关注手机、PC、可穿戴与XR等新品发布、技术路线与市场份额。
7. 半导体与硬科技：关注芯片、半导体、先进制造、材料设备与国产替代进展。
8. 智能汽车与出行：关注新能源、自动驾驶、车企产品节奏、销量定价与出海。
9. 内容与媒体行业：关注新闻业、短视频、影视综艺、平台规则、版权与创作者生态。
10. 数据与互联网治理：关注个人信息保护、数据安全、平台监管、反垄断与合规。
11. 创业与投资：关注融资事件、独角兽、风险投资、并购重组与创业趋势。
12. 社会民生与突发事件：关注公共安全、教育、医疗、就业与重大社会事件。
13. 科学前沿与航天：关注航天、量子、生命科学等科研突破与产业化进展。
14. 职场与数字生活：关注远程办公、效率工具、数字文化与职场趋势。


# 标题质量要求（即使匹配了上面的标签，符合以下特征的标题也请跳过）
# 可自由增删改，按你的偏好来
- 不要标题党/震惊体（如"震惊！"、"太可怕了！"、"竟然..."、"刚刚！"）
- 不要营销软文、广告推广类标题
"""


def _ensure_general_template() -> None:
    """确保通用模板文件存在：缺失则用内嵌默认内容创建。"""
    try:
        GENERAL_PATH.parent.mkdir(parents=True, exist_ok=True)
        if not GENERAL_PATH.exists():
            GENERAL_PATH.write_text(_DEFAULT_GENERAL_TEMPLATE, encoding="utf-8")
            logger.info("通用模板文件缺失，已用内嵌默认内容初始化: %s", GENERAL_PATH)
    except Exception as e:  # noqa: BLE001
        logger.warning("初始化通用模板失败: %s", e)


# ============ 标签缓存（内存 + 磁盘 JSON） ============
# key = compute_interests_hash 返回值 -> {"tags":[{tag,description}], "extracted_at": str}
_TAG_CACHE: Dict[str, Dict] = {}


def _load_cache() -> None:
    global _TAG_CACHE
    try:
        if CACHE_PATH.exists():
            data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _TAG_CACHE = data
    except Exception as e:  # noqa: BLE001
        logger.warning("加载 AI 标签缓存失败: %s", e)


_load_cache()
_ensure_general_template()


def _save_cache() -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        CACHE_PATH.write_text(
            json.dumps(_TAG_CACHE, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("保存 AI 标签缓存失败: %s", e)


_load_cache()


# ============ 分类结果缓存（内存 + 磁盘 JSON） ============
# 键 = f"{兴趣hash}|{标题hash}|{min_score}"
#   - 兴趣 hash 变化（AI 筛选词变化）→ 键不匹配 → 重算
#   - 标题 hash 变化（热榜变化）      → 键不匹配 → 重算
#   - 两者都不变                       → 命中缓存秒回
# 值 = {tags, results, matched_count, unmatched_count, source_hash, extracted_at, computed_at}
_RESULTS_CACHE: Dict[str, Dict] = {}
_RESULTS_CACHE_PATH = DATA_DIR / "ai_filter_results_cache.json"
_INFLIGHT: Dict[str, asyncio.Event] = {}   # 同键正在计算时用于等待去重
_WARMUP_TASKS: set = set()                 # 保持后台预热任务的强引用，避免被 GC
_RESULTS_TIMEOUT = 200                     # 秒；智谱免费版偶发偏慢，且热榜条数上涨到数百条后
                                            # 分批并发调用耗时可能超过 110s，放宽到 200s 避免误报「AI 分类超时」。
                                            # 前端 classifyTitles 超时同步放宽到 200s（见 web/frontend）。


def _load_results_cache() -> None:
    global _RESULTS_CACHE
    try:
        if _RESULTS_CACHE_PATH.exists():
            data = json.loads(_RESULTS_CACHE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _RESULTS_CACHE = data
    except Exception as e:  # noqa: BLE001
        logger.warning("加载 AI 分类结果缓存失败: %s", e)


_load_results_cache()


def _save_results_cache() -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        _RESULTS_CACHE_PATH.write_text(
            json.dumps(_RESULTS_CACHE, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("保存 AI 分类结果缓存失败: %s", e)


def _compute_titles_hash(titles: List[Dict]) -> str:
    """对标题内容（title+source）做归一化哈希，作为结果缓存键的一部分。"""
    norm = json.dumps(
        [{"t": t.get("title", ""), "s": t.get("source", "")} for t in titles],
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.md5(norm.encode("utf-8")).hexdigest()


def _resolve_interests_content(req: "ClassifyRequest", current_user: Dict) -> Optional[str]:
    """解析分类使用的兴趣描述：前端覆盖优先 -> 个人文件(按 username/当前用户) -> 通用模板。

    与 classify / warmup 共用，保证二者解析一致、结果缓存键匹配。
    返回兴趣文本（已 strip）或 None（无可用兴趣）。
    """
    interests = req.interests
    if interests and interests.strip():
        return interests.strip()
    _check_username_access(req.username, current_user)
    target = req.username or current_user.get("username")
    path = _ensure_user_file(target)
    if not path.exists() or not path.read_text(encoding="utf-8").strip():
        if GENERAL_PATH.exists():
            return GENERAL_PATH.read_text(encoding="utf-8")
        return None
    return path.read_text(encoding="utf-8").strip()


async def _do_classify_cached(
    interests_content: str,
    interests_hash: str,
    titles: List[Dict],
    titles_hash: str,
    min_score: float,
) -> tuple:
    """分类主流程（带内容感知结果缓存 + inflight 去重 + 整体超时兜底）。

    返回 (base_result, was_cached)：
    - 命中结果缓存则秒回（was_cached=True）；
    - 若同键正在计算（如后台预热），等待其完成后取缓存，避免重复消耗模型；
    - 否则计算并写缓存（was_cached=False）。
    base_result 不含标记字段，可直接作为响应 data 返回。
    """
    global _RESULTS_CACHE
    key = f"{interests_hash}|{titles_hash}|{min_score}"

    # 1) 命中结果缓存，秒回
    cached = _RESULTS_CACHE.get(key)
    if cached:
        return cached, True

    # 2) 同键正在计算（如后台预热），等待其完成再取缓存，避免重复消耗
    waiter = _INFLIGHT.get(key)
    if waiter is not None:
        try:
            await asyncio.wait_for(waiter.wait(), timeout=_RESULTS_TIMEOUT)
        except asyncio.TimeoutError:
            pass
        cached = _RESULTS_CACHE.get(key)
        if cached:
            return cached, True

    # 3) 再次确认（并发 race 兜底）后，亲自计算并写缓存
    waiter = _INFLIGHT.get(key)
    if waiter is not None:
        try:
            await asyncio.wait_for(waiter.wait(), timeout=_RESULTS_TIMEOUT)
        except asyncio.TimeoutError:
            pass
        cached = _RESULTS_CACHE.get(key)
        if cached:
            return cached, True

    event = asyncio.Event()
    _INFLIGHT[key] = event
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(_do_classify, titles, interests_content, min_score),
            timeout=_RESULTS_TIMEOUT,
        )
        result = dict(result)
        result["computed_at"] = datetime.now().isoformat()
        _RESULTS_CACHE[key] = result
        _save_results_cache()
        return result, False
    finally:
        _INFLIGHT.pop(key, None)
        event.set()


# ============ 配置读取与键名映射 ============
def _load_ai_filter_config() -> Dict:
    """读取 config.yaml 的 ai_filter 模块。"""
    try:
        if CONFIG_YAML_PATH.exists():
            with open(CONFIG_YAML_PATH, "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
            return cfg.get("ai_filter") or {}
    except Exception as e:  # noqa: BLE001
        logger.warning("读取 ai_filter 配置失败: %s", e)
    return {}


def _build_filter_config(ai_filter_cfg: Dict) -> Dict:
    """把 config.yaml 的小写 ai_filter 键映射为 AIFilter 期望的大写键。"""
    return {
        "BATCH_SIZE": int(ai_filter_cfg.get("batch_size", 200)),
        "MAX_CONCURRENCY": int(ai_filter_cfg.get("max_concurrency", 4)),
        "PROMPT_FILE": ai_filter_cfg.get("prompt_file", "prompt.txt"),
        "EXTRACT_PROMPT_FILE": ai_filter_cfg.get("extract_prompt_file", "extract_prompt.txt"),
        "UPDATE_TAGS_PROMPT_FILE": ai_filter_cfg.get("update_tags_prompt_file", "update_tags_prompt.txt"),
    }


def _effective_min_score() -> float:
    """统一入库/查询的领域标签阈值（去通用/个人模式区分）。

    通用模板与个人计划共用同一条分类管道：领域标签在入库时按此阈值预存，
    查询时直接读取预存标签即时返回，不再套用旧的 0.7 强相关门槛（那会导致通用
    模板因模型打分普遍 0.5~0.6 而被过滤成 0 匹配）。阈值可在 config.yaml 的
    ai_filter.taxonomy_min_score 配置（0.0 全量归属 ~ 0.5 严格筛选）。
    """
    return float(_load_ai_filter_config().get("taxonomy_min_score", 0.3))


def _build_ai_config() -> Dict:
    """把 app.core.ai_config 的小写键映射为 AIClient 期望的大写键。"""
    src = get_ai_config()
    return {
        "MODEL": src.get("model", ""),
        "API_KEY": src.get("api_key", ""),
        "API_BASE": src.get("api_base", ""),
        "TEMPERATURE": src.get("temperature", 0.7),
        "MAX_TOKENS": src.get("max_tokens", 2000),
        "TIMEOUT": src.get("timeout", 120),
        "NUM_RETRIES": src.get("num_retries", 1),
    }


def _make_filter() -> AIFilter:
    ai_cfg = _build_ai_config()
    # 分类/打分必须可复现：强制 temperature=0，避免相同内容每次匹配数大起大落
    ai_cfg["TEMPERATURE"] = 0.0
    filter_cfg = _build_filter_config(_load_ai_filter_config())
    return AIFilter(
        ai_cfg,
        filter_cfg,
        get_time_func=lambda: datetime.now().isoformat(),
        debug=False,
    )


# ============ 阶段 A：标签提取（带缓存） ============
def _extract_and_cache(interests_content: str) -> Dict:
    """始终调用阶段 A 提取标签并写入缓存，返回 {tags, hash, extracted_at}。"""
    af = _make_filter()
    h = af.compute_interests_hash(interests_content)
    tags_raw = af.extract_tags(interests_content)
    extracted_at = datetime.now().isoformat()
    _TAG_CACHE[h] = {"tags": tags_raw, "extracted_at": extracted_at}
    _save_cache()
    return {"tags": tags_raw, "hash": h, "extracted_at": extracted_at}


def _get_cached_or_extract(interests_content: str) -> Dict:
    """命中缓存则复用，否则提取并缓存。"""
    af = _make_filter()
    h = af.compute_interests_hash(interests_content)
    if h in _TAG_CACHE and _TAG_CACHE[h].get("tags"):
        entry = _TAG_CACHE[h]
        return {"tags": entry["tags"], "hash": h, "extracted_at": entry.get("extracted_at")}
    return _extract_and_cache(interests_content)


# ============ 阶段 A + B：分类主流程 ============
def _do_classify(titles_in: List[Dict], interests_content: str, min_score: float) -> Dict:
    af = _make_filter()

    # —— 阶段 A：标签（按 hash 缓存，命中则复用）——
    cached = _get_cached_or_extract(interests_content)
    tags_raw = cached["tags"]
    h = cached["hash"]
    extracted_at = cached["extracted_at"]

    # 为标签分配连续 id（与 classify_batch 的 tag_id 对应）
    tags = [
        {"id": i + 1, "tag": t["tag"], "description": t.get("description", "")}
        for i, t in enumerate(tags_raw)
    ]

    # —— 阶段 B：批量分类 ——
    title_objs = [
        {"id": i, "title": t.get("title", ""), "source": t.get("source", "")}
        for i, t in enumerate(titles_in)
    ]
    raw = af.classify_batch(title_objs, tags, interests_content)

    # 低于阈值视为未匹配
    results = [r for r in raw if r.get("relevance_score", 0) >= min_score]
    matched = len(results)

    return {
        "tags": tags,
        "results": results,
        "matched_count": matched,
        "unmatched_count": len(titles_in) - matched,
        "source_hash": h,
        "extracted_at": extracted_at,
    }


def _has_api_key() -> bool:
    return bool(get_ai_config().get("api_key"))


def _general_taxonomy_tags() -> List[Dict]:
    """返回通用 taxonomy 标签列表 [{id, tag, description}]（领域标签的权威 id 空间）。

    优先用标签缓存（LLM 提取，与入库打标的 tag_id 对齐）；
    缓存缺失且无 API Key 时，按通用模板的编号行兜底解析，保证前端仍有标签名可渲染。
    """
    try:
        if GENERAL_PATH.exists():
            general = GENERAL_PATH.read_text(encoding="utf-8")
            cached = _get_cached_or_extract(general)
            tags_raw = cached.get("tags") or []
            if tags_raw:
                return [
                    {"id": i + 1, "tag": t["tag"], "description": t.get("description", "")}
                    for i, t in enumerate(tags_raw)
                ]
    except Exception:  # noqa: BLE001
        pass
    # 兜底：从通用模板编号行解析（如 "1. 时政与公共政策：..."）
    tags: List[Dict] = []
    if GENERAL_PATH.exists():
        for line in GENERAL_PATH.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*\d+[、.]\s*(.+?)\s*[:：]\s*(.*)$", line)
            if m:
                tags.append({
                    "id": len(tags) + 1,
                    "tag": m.group(1).strip(),
                    "description": m.group(2).strip(),
                })
    return tags


def _fetch_stored_domain_tags(urls: List[str]) -> Dict:
    """经 rag_service 的 /kb/payload-by-urls 批量取回预存领域标签与摘要。

    返回 {url: {ai_tag_ids, ai_tags, ai_summary}}。失败返回 {}（不影响即时筛选，
    由调用方回退到 LLM 分类）。
    """
    if not urls:
        return {}
    endpoint = os.getenv(
        "KB_PAYLOAD_BY_URLS_URL", "http://127.0.0.1:8005/kb/payload-by-urls"
    )
    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(endpoint, json={"urls": urls})
        if resp.status_code == 200:
            data = resp.json() or {}
            return data.get("data", {}) or {}
    except Exception as e:  # noqa: BLE001
        logger.warning("读取预存领域标签失败（已忽略，回退分类）: %s", e)
    return {}


# ============ 多用户兴趣文件解析 ============
def _user_interests_path(username: str) -> Path:
    """个人兴趣文件：custom/ai/{username}_interests.txt。"""
    safe = "".join(c for c in username if c.isalnum() or c in ("-", "_", "."))
    return CUSTOM_AI_DIR / f"{safe}_interests.txt"


def _ensure_user_file(username: str) -> Path:
    """确保个人兴趣文件存在：不存在则从通用模板复制初始化。"""
    path = _user_interests_path(username)
    if path.exists():
        return path
    CUSTOM_AI_DIR.mkdir(parents=True, exist_ok=True)
    if GENERAL_PATH.exists():
        shutil.copy2(GENERAL_PATH, path)
    else:
        # 兜底：通用模板文件异常时，用内嵌默认内容初始化，避免空文件
        path.write_text(_DEFAULT_GENERAL_TEMPLATE, encoding="utf-8")
    return path


def _resolve_interests_scope(
    scope: str,
    target_username: Optional[str],
    current_user: Dict,
    write: bool = False,
) -> tuple:
    """解析读写目标文件与权限。

    返回 (path, is_general, owner)：
    - scope='general'：操作通用模板（读取：所有登录用户；写入：仅超管）
    - 否则：操作当前登录用户的个人文件（target_username 仅超管可指定他人）
    权限：个人文件仅本人或超管可读写；通用模板读取开放、写入仅超管。
    """
    is_super = current_user.get("role") == "super_admin"
    current_username = current_user.get("username")

    # 通用模板
    if scope == "general":
        # 读取开放给所有登录用户；写入（保存/重新提取）仅超管
        if write and not is_super:
            raise HTTPException(status_code=403, detail="仅超级管理员可编辑通用模板")
        return GENERAL_PATH, True, None

    # 个人文件：确定目标用户
    if target_username and target_username != current_username:
        if not is_super:
            raise HTTPException(status_code=403, detail="无权限操作其他用户的兴趣文件")
        owner = target_username
    else:
        owner = current_username

    return _ensure_user_file(owner), False, owner


def _check_username_access(username: Optional[str], current_user: Dict) -> None:
    """校验 username 参数访问权限：仅本人或超管可访问他人。否则 403。"""
    if username and username != current_user.get("username"):
        if current_user.get("role") != "super_admin":
            raise HTTPException(status_code=403, detail="无权限访问其他用户的兴趣文件")


# ============ 请求模型 ============
class ClassifyRequest(BaseModel):
    titles: List[Dict]  # [{"title": str, "source": str}]
    interests: Optional[str] = None  # 可选：前端临时覆盖兴趣描述
    username: Optional[str] = None  # 可选：定位个人兴趣文件；不传则回退通用模板


class ClassifyResponse(BaseModel):
    success: bool
    data: Dict = {}
    message: str = ""


class DomainFilterRequest(BaseModel):
    items: List[Dict]  # [{"title": str, "source": str, "url": str}]
    interests: Optional[str] = None  # 预留：当前统一走通用 taxonomy
    username: Optional[str] = None  # 预留：个人兴趣复用同一 taxonomy


class InterestsRequest(BaseModel):
    content: str
    scope: str = "user"          # "user" 个人文件 | "general" 通用模板（仅超管）
    target_username: Optional[str] = None  # 超管可指定他人用户名


# ============ 兴趣描述读写 ============
@router.get("/interests")
async def get_interests(
    scope: str = "user",
    target_username: Optional[str] = None,
    current_user: Dict = Depends(get_current_user),
):
    """读取兴趣描述。默认读当前用户个人文件（自动从通用模板初始化）；
    超管可传 scope=general 读通用模板，或 target_username 读他人文件。"""
    try:
        path, is_general, _owner = _resolve_interests_scope(scope, target_username, current_user, write=False)
        if not path.exists():
            return {
                "success": True,
                "data": {
                    "content": "",
                    "exists": False,
                    "modified_time": None,
                    "scope": "general" if is_general else "user",
                    "is_personalized": False,
                },
            }
        content = path.read_text(encoding="utf-8")
        mtime = datetime.fromtimestamp(path.stat().st_mtime).isoformat()
        # 是否个性化：个人文件存在、且有效内容与通用模板不同（基于归一化内容比较）。
        is_personalized = False
        if not is_general:
            af = _make_filter()
            if GENERAL_PATH.exists():
                is_personalized = af.compute_interests_hash(content) != af.compute_interests_hash(
                    GENERAL_PATH.read_text(encoding="utf-8")
                )
            else:
                is_personalized = True
        return {
            "success": True,
            "data": {
                "content": content,
                "exists": True,
                "modified_time": mtime,
                "scope": "general" if is_general else "user",
                "is_personalized": is_personalized,
            },
        }
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        logger.exception("读取兴趣描述失败")
        raise HTTPException(status_code=500, detail="读取兴趣描述失败，请稍后重试")


@router.put("/interests")
async def save_interests(
    req: InterestsRequest,
    current_user: Dict = Depends(get_current_user),
):
    """保存兴趣描述（写盘前自动备份）。本人写本人文件；超管可写通用模板或他人文件。"""
    try:
        path, is_general, owner = _resolve_interests_scope(req.scope, req.target_username, current_user, write=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            backup_dir = CONFIG_DIR / "backups"
            backup_dir.mkdir(parents=True, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            prefix = "ai_interests_general" if is_general else f"{owner}_interests"
            shutil.copy2(path, backup_dir / f"{prefix}_{ts}.txt.bak")

        path.write_text(req.content, encoding="utf-8")
        return {
            "success": True,
            "message": "兴趣描述已保存",
            "data": {"modified_time": datetime.now().isoformat(), "scope": req.scope},
        }
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        logger.exception("保存兴趣描述失败")
        raise HTTPException(status_code=500, detail="保存兴趣描述失败，请稍后重试")


# ============ 标签概览 / 重新提取 ============
def _load_interests_for_user(username: Optional[str], current_user: Dict) -> tuple:
    """返回 (content, hash) ：优先个人文件（自动初始化），否则回退通用模板。
    带权限校验：指定他人文件仅超管可访问，否则 403。"""
    af = _make_filter()
    _check_username_access(username, current_user)
    if username:
        path = _ensure_user_file(username)
    else:
        # 未指定用户名：普通用户读本人文件，超管读通用模板
        if current_user.get("role") == "super_admin":
            path = GENERAL_PATH
        else:
            path = _ensure_user_file(current_user.get("username"))
    if not path.exists():
        if GENERAL_PATH.exists():
            path = GENERAL_PATH
        else:
            return "", None
    content = path.read_text(encoding="utf-8")
    return content, af.compute_interests_hash(content)


@router.get("/tags")
async def get_tags(
    username: Optional[str] = None,
    current_user: Dict = Depends(get_current_user),
):
    """返回指定用户（或当前用户）兴趣对应的缓存标签，无缓存则惰性提取。"""
    try:
        content, h = _load_interests_for_user(username, current_user)
        if not content:
            return {
                "success": True,
                "data": {"hash": None, "tags": [], "extracted_at": None, "cached": False},
            }
        if h in _TAG_CACHE and _TAG_CACHE[h].get("tags"):
            entry = _TAG_CACHE[h]
            return {
                "success": True,
                "data": {
                    "hash": h,
                    "tags": entry["tags"],
                    "extracted_at": entry.get("extracted_at"),
                    "cached": True,
                },
            }
        # 无 API Key 时不惰性提取，避免 500（前端据此提示去配置）
        if not _has_api_key():
            return {
                "success": True,
                "data": {"hash": h, "tags": [], "extracted_at": None, "cached": False},
                "message": "未配置 AI API Key，暂无标签",
            }
        res = await asyncio.to_thread(_extract_and_cache, content)
        return {
            "success": True,
            "data": {
                "hash": res["hash"],
                "tags": res["tags"],
                "extracted_at": res["extracted_at"],
                "cached": False,
            },
        }
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        logger.exception("获取标签失败")
        raise HTTPException(status_code=500, detail="获取标签失败，请稍后重试")


@router.post("/extract-tags")
async def extract_tags(
    scope: str = "user",
    target_username: Optional[str] = None,
    current_user: Dict = Depends(get_current_user),
):
    """强制重新提取标签（阶段 A）并刷新缓存。本人重提个人文件；超管可重提通用模板或他人文件。"""
    try:
        if not _has_api_key():
            raise HTTPException(
                status_code=400,
                detail="未配置 AI API Key，请先在「AI 智能配置」页填写后重试",
            )
        path, is_general, owner = _resolve_interests_scope(scope, target_username, current_user, write=True)
        if not path.exists():
            # 个人文件不存在时从通用模板初始化（使用正确的目标用户，而非当前超管本人）
            path = _ensure_user_file(owner or current_user.get("username"))
        content = path.read_text(encoding="utf-8")
        res = await asyncio.to_thread(_extract_and_cache, content)
        return {
            "success": True,
            "message": f"已提取 {len(res['tags'])} 个标签",
            "data": {
                "hash": res["hash"],
                "tags": [
                    {"id": i + 1, "tag": t["tag"], "description": t.get("description", "")}
                    for i, t in enumerate(res["tags"])
                ],
                "extracted_at": res["extracted_at"],
            },
        }
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        logger.exception("提取标签失败")
        raise HTTPException(status_code=500, detail="提取标签失败，请稍后重试")


# ============ 分类（热榜首页调用） ============
@router.post("/classify", response_model=ClassifyResponse)
async def classify(req: ClassifyRequest, current_user: Dict = Depends(get_current_user)):
    """对一批热榜标题做 AI 分类，返回标签与每条新闻的相关度评分。

    流程：解析兴趣描述 -> 计算内容哈希 -> 命中结果缓存则秒回（已预热场景），
    否则调用 _do_classify 计算并写缓存（含 110s 整体超时兜底）。
    兴趣来源：前端 interests 覆盖优先 -> 个人文件（按 username 或当前登录用户） -> 通用模板。
    """
    if not req.titles:
        return ClassifyResponse(
            success=True,
            data={"tags": [], "results": [], "matched_count": 0, "unmatched_count": 0},
        )
    try:
        if not _has_api_key():
            return ClassifyResponse(
                success=False,
                message="未配置 AI API Key，请先在「AI 智能配置」页填写后重试",
            )

        interests = _resolve_interests_content(req, current_user)
        if not interests:
            return ClassifyResponse(
                success=False,
                message="未找到兴趣描述，请在「AI 筛选配置」中编辑兴趣文件",
            )

        af = _make_filter()
        interests_hash = af.compute_interests_hash(interests)
        titles_hash = _compute_titles_hash(req.titles)
        min_score = _effective_min_score()

        try:
            result, was_cached = await _do_classify_cached(
                interests, interests_hash, req.titles, titles_hash, min_score
            )
        except asyncio.TimeoutError:
            return ClassifyResponse(
                success=False,
                message="AI 分类超时，请稍后重试或缩小数据范围",
            )

        suffix = "（已缓存）" if was_cached else ""
        return ClassifyResponse(
            success=True,
            data=result,
            message=f"已匹配 {result['matched_count']} 条 · {len(result['tags'])} 个标签{suffix}",
        )
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        logger.exception("AI 分类失败")
        return ClassifyResponse(success=False, message="AI 分类失败，请稍后重试")


@router.post("/warmup", response_model=ClassifyResponse)
async def warmup(req: ClassifyRequest, current_user: Dict = Depends(get_current_user)):
    """后台预热：热榜数据加载后由前端 fire-and-forget 触发。

    立即返回，不阻塞；后台计算分类并写结果缓存。用户点击 AI 筛选时若已缓存则秒回。
    无 API Key / 无兴趣描述 / 已缓存 / 预热进行中 时直接跳过，避免无意义消耗。
    """
    if not req.titles:
        return ClassifyResponse(success=True, message="无标题，跳过预热", data={"state": "skipped"})
    try:
        if not _has_api_key():
            return ClassifyResponse(success=True, message="未配置 AI API Key，跳过预热", data={"state": "skipped"})
        interests = _resolve_interests_content(req, current_user)
        if not interests:
            return ClassifyResponse(success=True, message="未找到兴趣描述，跳过预热", data={"state": "skipped"})

        af = _make_filter()
        interests_hash = af.compute_interests_hash(interests)
        titles_hash = _compute_titles_hash(req.titles)
        min_score = _effective_min_score()
        key = f"{interests_hash}|{titles_hash}|{min_score}"

        if key in _RESULTS_CACHE:
            return ClassifyResponse(success=True, message="已缓存，无需预热", data={"state": "cached"})
        if key in _INFLIGHT:
            return ClassifyResponse(success=True, message="预热进行中", data={"state": "running"})

        # 后台触发计算（不阻塞响应）
        task = asyncio.create_task(
            _warmup_run(interests, interests_hash, req.titles, titles_hash, min_score)
        )
        _WARMUP_TASKS.add(task)
        task.add_done_callback(_WARMUP_TASKS.discard)
        return ClassifyResponse(success=True, message="已触发后台预热", data={"state": "triggered"})
    except Exception as e:  # noqa: BLE001
        logger.warning("AI 预热请求处理失败: %s", e)
        return ClassifyResponse(success=True, message="预热触发失败，已忽略", data={"state": "error"})


# ============ 即时筛选（读预存领域标签，秒回） ============
@router.post("/domain-filter", response_model=ClassifyResponse)
async def domain_filter(req: DomainFilterRequest, current_user: Dict = Depends(get_current_user)):
    """即时 AI 筛选：直接读取 Qdrant 预存的领域标签（ai_tag_ids）分组返回，不逐条调大模型。

    与 /classify 返回完全兼容的 {tags, results, matched_count, unmatched_count} 结构，
    另附带 summaries（按 news_item_id 索引的 AI 摘要）供前端卡片展示。
    预存标签由入库阶段（import_to_kb 的 _apply_domain_tags_and_summary）统一写入，
    因此点击筛选可秒回。若某批次完全无预存标签（如尚未入库打标）且有 API Key，
    则回退到 /classify 的 LLM 分类，避免结果空降级。
    """
    items = req.items or []
    if not items:
        return ClassifyResponse(
            success=True,
            data={"tags": [], "results": [], "matched_count": 0, "unmatched_count": 0, "summaries": {}},
        )
    try:
        tags = _general_taxonomy_tags()
        if not tags:
            return ClassifyResponse(success=False, message="通用模板为空，无法解析领域标签")
        n_tags = len(tags)

        urls = [it.get("url") for it in items]
        stored = await asyncio.to_thread(_fetch_stored_domain_tags, urls)

        results = []
        summaries: Dict[str, str] = {}
        matched = 0
        for i, it in enumerate(items):
            u = it.get("url")
            entry = stored.get(u) if u else None
            if entry and entry.get("ai_tag_ids"):
                for t in entry.get("ai_tags", []):
                    tid = t.get("tag_id")
                    if not isinstance(tid, int) or tid < 1 or tid > n_tags:
                        continue
                    results.append({
                        "news_item_id": i,
                        "tag_id": tid,
                        "relevance_score": float(t.get("score", 0.5)),
                    })
                s = (entry.get("ai_summary") or "").strip()
                if s:
                    summaries[str(i)] = s
                matched += 1

        # 完全无预存标签：回退到 LLM 分类（保持兼容，不降级为空）
        if matched == 0 and _has_api_key():
            general = GENERAL_PATH.read_text(encoding="utf-8") if GENERAL_PATH.exists() else ""
            if general.strip():
                titles = [
                    {"title": it.get("title", ""), "source": it.get("source", "")} for it in items
                ]
                try:
                    cached = _get_cached_or_extract(general)
                    base, _ = await _do_classify_cached(
                        general,
                        cached["hash"],
                        titles,
                        _compute_titles_hash(titles),
                        _effective_min_score(),
                    )
                    base = dict(base)
                    base["summaries"] = {}
                    return ClassifyResponse(success=True, data=base, message="即时标签缺失，已回退 LLM 分类")
                except Exception as e:  # noqa: BLE001
                    logger.warning("即时筛选回退 LLM 分类失败: %s", e)

        unmatched = len(items) - matched
        return ClassifyResponse(
            success=True,
            data={
                "tags": tags,
                "results": results,
                "matched_count": matched,
                "unmatched_count": unmatched,
                "summaries": summaries,
            },
            message=f"即时匹配 {matched} 条 · {n_tags} 个标签（预存领域标签）",
        )
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        logger.exception("即时 AI 筛选失败")
        return ClassifyResponse(success=False, message="即时 AI 筛选失败，请稍后重试")


# ============ 内部预计算端点（KB 入库打标签 + 预热分类缓存） ============
def _is_internal_call(request: Request) -> bool:
    """内部端点鉴权：配置了 AI_PRECOMPUTE_TOKEN 时校验 X-Internal-Token 头；
    未配置时仅允许无反代转发头的本机(localhost)直连调用，防止反向代理场景下
    外部请求的 client.host 被识别为 127.0.0.1 而绕过鉴权。"""
    token = os.getenv("AI_PRECOMPUTE_TOKEN")
    if token:
        provided = request.headers.get("X-Internal-Token") or ""
        return hmac.compare_digest(provided, token)
    # 经过反向代理的请求一律视为外部请求
    for header in ("x-forwarded-for", "x-real-ip", "forwarded", "cf-connecting-ip"):
        if request.headers.get(header):
            return False
    host = (request.client.host if request.client else "") or ""
    return host in ("127.0.0.1", "::1", "localhost")


def _precompute_generic(title_objs, interests_content):
    """用通用模板对一批标题做一次 classify_batch。

    返回 (cache_entry, best_map, cache_key)：
    - cache_entry：与 _do_classify 输出兼容的分类结果，写入 _RESULTS_CACHE 后
      可被 /classify（通用模板、同标题集合）命中，实现秒回。
    - best_map：每个标题(id)的最佳话题标签（含未达 min_score 的），供 KB 打标签。
    - cache_key：与 /classify 一致的 `兴趣hash|标题hash|min_score`。
    """
    af = _make_filter()
    cached = _get_cached_or_extract(interests_content)
    tags = [
        {"id": i + 1, "tag": t["tag"], "description": t.get("description", "")}
        for i, t in enumerate(cached["tags"])
    ]
    min_score = _effective_min_score()
    raw = af.classify_batch(title_objs, tags, interests_content)
    results = [r for r in raw if r.get("relevance_score", 0) >= min_score]
    best_map: Dict[str, Dict] = {}
    for r in raw:
        tid = r.get("tag_id")
        if tid is None or tid < 1 or tid > len(tags):
            continue
        best_map[str(r.get("news_item_id"))] = {
            "tag_id": tid,
            "tag": tags[tid - 1]["tag"],
            "score": r.get("relevance_score", 0.0),
        }
    titles = [{"title": t["title"], "source": t["source"]} for t in title_objs]
    cache_key = f"{cached['hash']}|{_compute_titles_hash(titles)}|{min_score}"
    entry = {
        "tags": tags,
        "results": results,
        "matched_count": len(results),
        "unmatched_count": len(title_objs) - len(results),
        "source_hash": cached["hash"],
        "extracted_at": cached.get("extracted_at"),
        "computed_at": datetime.now().isoformat(),
    }
    return entry, best_map, cache_key


# 话题归类提示：为每条新闻打【多个】领域话题标签（0~3 个，独立于兴趣相关度阈值），
# 用于知识库按话题过滤/检索（每条新闻都应有话题标签，跨领域可多标签）。
_TOPIC_SYSTEM = (
    "你是专业的新闻话题分类助手。请根据给定的固定话题体系，为每条新闻判定其所属的"
    "全部话题类别。一条新闻可属于 0 到 3 个话题：完全无关的返回空列表；"
    "仅沾边给 1 个；跨领域（如同时涉财经与科技）可给 2~3 个。"
)
_TOPIC_USER = (
    "固定话题体系（共 {tag_count} 类，编号从 1 开始）：\n{tags_list}\n\n"
    "待分类新闻（每行：序号. [来源] 标题 | 摘要）：\n{news_list}\n\n"
    "请为【每一条】新闻输出它所属的全部话题类别（0~3 个）。"
    "每条话题的 relevance_score 表示该新闻与这一话题的相关度"
    "（0~1，1.0 完全相关，0.5 部分相关）。只保留真正相关的类别"
    "（relevance_score >= {min_score}），完全无关或不沾边的不要输出。"
    "输出 JSON 数组，例如："
    "[{\"id\": 1, \"tags\": [{\"tag_id\": 3, \"score\": 0.8}, {\"tag_id\": 5, \"score\": 0.6}]}, "
    "{\"id\": 2, \"tags\": []}]。"
    "id 必须与上面新闻序号一致，tag_id 必须是体系中的合法编号。只输出 JSON，不要其它文字。"
)


# 领域关键词兜底词典：当 LLM 分类失败（如触发供应商内容审核）或整批未产出时，
# 用确定性关键词匹配为每条新闻补齐基础领域标签，保证入库环节不丢失标签覆盖。
# 每个标签配核心词，命中即给标签（score 按命中强度归一化）。
_TAG_KEYWORDS: Dict[int, List[str]] = {
    1:  ["政策", "政务", "法规", "立法", "治理", "国务院", "部委", "改革", "条例", "监管"],
    2:  ["国际", "外交", "地缘", "冲突", "中美", "贸易战", "制裁", "联合国", "双边", "海外", "会谈"],
    3:  ["股市", "汇率", "货币", "央行", "GDP", "财报", "上市", "融资", "基金", "债券", "经济", "金融"],
    4:  ["腾讯", "阿里", "字节", "华为", "Meta", "Google", "苹果", "微软", "平台", "互联网", "电商"],
    5:  ["AI", "大模型", "机器学习", "算力", "GPT", "LLM", "深度学习", "算法", "智能"],
    6:  ["手机", "PC", "笔记本", "可穿戴", "XR", "平板", "发布"],
    7:  ["芯片", "半导体", "晶圆", "光刻", "制程", "国产替代", "集成电路", "硬件"],
    8:  ["新能源", "电动", "自动驾驶", "车企", "续航", "充电桩", "蔚来", "理想", "小鹏", "汽车"],
    9:  ["短视频", "影视", "综艺", "版权", "创作者", "新闻业", "平台规则", "媒体"],
    10: ["数据保护", "隐私", "数据安全", "反垄断", "合规", "个人信息", "网络安全管理"],
    11: ["融资", "独角兽", "风投", "并购", "创业", "估值", "投资"],
    12: ["教育", "医疗", "就业", "社保", "公共安全", "突发", "灾害", "民生"],
    13: ["航天", "火箭", "卫星", "量子", "生命科学", "科研", "突破", "太空"],
    14: ["远程办公", "效率工具", "职场", "数字文化", "办公", "数字化"],
}


def _keyword_fallback(title_objs, tags):
    """关键词确定性兜底：返回与 _tag_topics 同构的 {orig_key: [{tag_id,tag,score}]}。

    仅作为 LLM 路径的兜底，不追求精细打分——命中即给 0.5~0.85 的适中分数，
    保证每条新闻至少进入其字面最相关的大类，避免即时筛选因缺标签而落空。
    """
    out: Dict[str, List[Dict]] = {}
    for t in title_objs:
        text = f"{t.get('title', '')} {t.get('summary', '') or t.get('text', '')}".lower()
        hit: List[Dict] = []
        for tag in tags:
            tid = tag["id"]
            kws = _TAG_KEYWORDS.get(tid, [])
            if not kws:
                continue
            n = sum(1 for k in kws if k.lower() in text)
            if n > 0:
                score = min(0.85, 0.5 + 0.07 * (n - 1))
                hit.append({"tag_id": tid, "tag": tag["tag"], "score": round(score, 2)})
        if hit:
            out[str(t["id"])] = hit
    return out


def _parse_topic_multi(resp, titles, tags):
    """解析多标签话题分类响应：[{id, tags:[{tag_id,score}]}, ...]。"""
    af = _make_filter()
    try:
        data = af._extract_json(resp)
    except Exception:  # noqa: BLE001
        return []
    if not isinstance(data, list):
        return []
    title_ids = {t["id"] for t in titles}
    tag_id_set = {t["id"] for t in tags}
    out = []
    for item in data:
        if not isinstance(item, dict):
            continue
        nid = item.get("id")
        if nid not in title_ids:
            continue
        kept = []
        for tm in (item.get("tags") or []):
            if not isinstance(tm, dict):
                continue
            tid = tm.get("tag_id")
            if tid not in tag_id_set:
                continue
            try:
                score = float(tm.get("score", 0.5))
            except (TypeError, ValueError):
                score = 0.5
            kept.append({"news_item_id": nid, "tag_id": tid, "score": score})
        out.append({"news_item_id": nid, "tags": kept})
    return out


def _tag_topics(title_objs, interests_content, _depth=0):
    """为每条新闻打【多个】领域话题标签（0~3 个，独立于兴趣相关度阈值）。

    与 _precompute_generic 的兴趣相关度分类解耦：后者只返回匹配兴趣的标题，
    未匹配的会被丢弃；而话题归类保证每条新闻都有话题标签（可多个），供知识库
    按话题过滤/检索。返回 {orig_key(str): [{tag_id, tag, score}, ...]}。

    健壮性：若整批因个别标题触发审核而拒答（整批无产出），则对半递归拆分重试，
    把敏感标题隔离，其余正常打标签（depth 上限防止无限分裂）。
    """
    if not title_objs:
        return {}
    af = _make_filter()
    cached = _get_cached_or_extract(interests_content)
    tags = [
        {"id": i + 1, "tag": t["tag"], "description": t.get("description", "")}
        for i, t in enumerate(cached["tags"])
    ]
    min_score = _effective_min_score()
    # 用连续整数序号喂给 LLM（更可靠），再映射回原始 key
    seq_news = list(enumerate(title_objs, start=1))
    tags_list = "\n".join(f"{t['id']}. {t['tag']}" for t in tags)
    news_list = "\n".join(
        f"{i}. [{t.get('source', '')}] {t['title']}"
        + (f" | {t['summary'][:200]}" if t.get("summary") else "")
        for i, t in seq_news
    )
    user = (
        _TOPIC_USER.replace("{tag_count}", str(len(tags)))
        .replace("{tags_list}", tags_list)
        .replace("{news_list}", news_list)
        .replace("{min_score}", f"{min_score:.2f}")
    )
    messages = [
        {"role": "system", "content": _TOPIC_SYSTEM},
        {"role": "user", "content": user},
    ]
    seq_titles = [
        {"id": i, "title": t["title"], "source": t.get("source", "")} for i, t in seq_news
    ]
    parsed: list = []
    try:
        resp = af.client.chat(messages)
        parsed = _parse_topic_multi(resp, seq_titles, tags)
    except Exception as e:  # noqa: BLE001
        logger.warning("话题多标签分类失败: %s", e)
    m: Dict[str, List[Dict]] = {}
    for r in parsed:
        nid = r.get("news_item_id")
        if not (isinstance(nid, int) and 1 <= nid <= len(title_objs)):
            continue
        orig_key = title_objs[nid - 1]["id"]
        tag_list = []
        for tm in r.get("tags", []) or []:
            tid = tm.get("tag_id")
            score = tm.get("score", 0.0)
            if tid is None or not (1 <= tid <= len(tags)):
                continue
            if score < min_score:
                continue
            tag_list.append({"tag_id": tid, "tag": tags[tid - 1]["tag"], "score": score})
        if tag_list:
            m[str(orig_key)] = tag_list
    # LLM 整批未产出（失败/被审核拦截/全未匹配）：关键词确定性兜底，保证不丢标签
    if not m:
        m = _keyword_fallback(title_objs, tags)
    # 仍为空且可再分：对半拆分重试，隔离触发审核的个别标题（仅当 LLM 成功路径可用时）
    if not m and len(title_objs) > 1 and _depth < 6:
        mid = len(title_objs) // 2
        m = _tag_topics(title_objs[:mid], interests_content, _depth + 1)
        m.update(_tag_topics(title_objs[mid:], interests_content, _depth + 1))
    return m


# 一句话摘要提示（best-effort，入库阶段为缺失摘要的文章轻量生成）
_SUMMARY_SYSTEM = (
    "你是一个新闻摘要助手。请用一句话（不超过 60 字）客观概括给定文章的核心内容，"
    "不要评论、不要复述标题。"
)
_SUMMARY_USER = "文章标题：{title}\n文章内容：\n{text}\n\n请输出一句话摘要："


class SummarizeRequest(BaseModel):
    items: List[Dict]  # [{key, title, text}]；text 建议控制在 ~1500 字内


@router.post("/summarize")
async def summarize(req: SummarizeRequest, request: Request):
    """内部端点：批量生成文章一句话摘要（best-effort，失败不影响调用方）。

    仅允许内部调用；未配置 API Key 时返回 success=False 由调用方兜底。
    """
    if not _is_internal_call(request):
        raise HTTPException(status_code=403, detail="仅允许内部调用")
    if not _has_api_key():
        return {"success": False, "message": "未配置 AI API Key"}
    items = req.items or []
    if not items:
        return {"success": True, "data": {"mapping": {}}}
    af = _make_filter()

    def _summarize_one(title: str, text: str) -> str:
        return af.client.chat([
            {"role": "system", "content": _SUMMARY_SYSTEM},
            {"role": "user", "content": _SUMMARY_USER.replace("{title}", title).replace("{text}", text)},
        ]) or ""

    mapping: Dict[str, str] = {}
    for it in items:
        key = it.get("key") or ""
        title = it.get("title", "")
        text = (it.get("text") or "")[:1500]
        if not text:
            continue
        try:
            resp = await asyncio.to_thread(_summarize_one, title, text)
            s = (resp or "").strip()
            if s:
                mapping[key] = s
        except Exception:  # noqa: BLE001
            logger.warning("摘要生成失败 key=%s", key, exc_info=True)
    return {"success": True, "data": {"mapping": mapping}}


class PrecomputeRequest(BaseModel):
    items: Optional[List[Dict]] = None  # [{key, title, source}]；为空时按 scope 模式
    scope: Optional[str] = None        # "today"：加载今日热榜整体预计算（预热 /classify）


@router.post("/precompute")
async def precompute(req: PrecomputeRequest, request: Request):
    """内部端点：KB 入库时为每条热榜打 AI 话题标签，并预热通用模板分类缓存。

    - items 传入：对给定条目计算多标签，返回 {key: [{tag_id, tag, score}, ...]} 供导入进程写入 KB；
      同时把这批整体结果写入持久缓存（与 /classify 同键结构）。
    - scope="today" 且无 items：加载今日热榜（与前端一致来源）整体预计算并写缓存，
      使热榜首页 AI 筛选默认命中缓存秒回。
    大模型不可用时返回 success=False，由调用方优雅跳过，不影响 KB 导入主流程。
    """
    if not _is_internal_call(request):
        raise HTTPException(status_code=403, detail="仅允许内部调用")
    if not _has_api_key():
        return {"success": False, "message": "未配置 AI API Key，跳过预计算"}
    interests = GENERAL_PATH.read_text(encoding="utf-8") if GENERAL_PATH.exists() else ""
    if not interests.strip():
        return {"success": False, "message": "通用模板为空，跳过预计算"}

    # 模式一：scope=today 整体预热（与前端热榜来源一致，命中 /classify 缓存）
    if not req.items and req.scope == "today":
        try:
            from app.integrations import TrendRadarReader
            from hot_content_bridge.config import BridgeConfig
            import datetime as _dt

            today = _dt.datetime.now().strftime("%Y-%m-%d")
            reader = TrendRadarReader(BridgeConfig.load())
            _, hotspots = reader.get_hotspots_with_articles(today)
            title_objs = [
                {
                    "id": f"hotspot-{h.get('platform_id')}-{h.get('news_id')}",
                    "title": h.get("title", ""),
                    "source": h.get("platform_name") or h.get("platform") or "",
                }
                for h in hotspots
                if h.get("title")
            ]
        except Exception:  # noqa: BLE001
            logger.exception("加载今日热榜失败")
            return {"success": False, "message": "加载今日热榜失败，请稍后重试"}
        if not title_objs:
            return {"success": True, "message": "今日无热榜", "data": {"computed": 0}}
        # 幂等：若今日分类已缓存（标题集合未变）则跳过，避免每次 KB 导入都重算大模型
        try:
            af = _make_filter()
            min_score = _effective_min_score()
            cached = _get_cached_or_extract(interests)
            titles = [{"title": t["title"], "source": t["source"]} for t in title_objs]
            key = f"{cached['hash']}|{_compute_titles_hash(titles)}|{min_score}"
            if key in _RESULTS_CACHE:
                return {
                    "success": True,
                    "message": "今日分类已缓存，跳过",
                    "data": {"computed": 0, "cached": True},
                }
        except Exception:  # noqa: BLE001
            pass  # 幂等检查异常不阻断后续真实计算
        try:
            entry, _, key = await asyncio.wait_for(
                asyncio.to_thread(_precompute_generic, title_objs, interests),
                timeout=_RESULTS_TIMEOUT,
            )
            _RESULTS_CACHE[key] = entry
            _save_results_cache()
            return {
                "success": True,
                "message": f"今日热榜预计算完成 {len(title_objs)} 条",
                "data": {"computed": len(title_objs), "matched": entry["matched_count"]},
            }
        except asyncio.TimeoutError:
            return {"success": False, "message": "预计算超时"}
        except Exception:  # noqa: BLE001
            logger.exception("今日热榜预计算失败")
            return {"success": False, "message": "预计算失败，请稍后重试"}

    # 模式二：指定 items 打标签（KB 入库环节调用）——独立的话题归类，每条热点必有话题
    items = req.items or []
    if not items:
        return {"success": True, "message": "无 items", "data": {"mapping": {}}}
    title_objs = [
        {
            "id": it.get("key") or f"k-{i}",
            "title": it.get("title", ""),
            "source": it.get("source", ""),
            "summary": it.get("summary", ""),
        }
        for i, it in enumerate(items)
    ]
    try:
        best_map = await asyncio.wait_for(
            asyncio.to_thread(_tag_topics, title_objs, interests),
            timeout=_RESULTS_TIMEOUT,
        )
        return {
            "success": True,
            "data": {"mapping": best_map, "computed": len(best_map)},
        }
    except asyncio.TimeoutError:
        return {"success": False, "message": "预计算超时"}
    except Exception:  # noqa: BLE001
        logger.exception("热点预计算失败")
        return {"success": False, "message": "预计算失败，请稍后重试"}


async def _warmup_run(
    interests_content: str,
    interests_hash: str,
    titles: List[Dict],
    titles_hash: str,
    min_score: float,
) -> None:
    """后台预热任务：计算并写缓存，异常仅记录不抛出。"""
    try:
        await _do_classify_cached(interests_content, interests_hash, titles, titles_hash, min_score)
    except asyncio.TimeoutError:
        logger.warning("AI 预热超时（key=%s|%s|%s）", interests_hash, titles_hash, min_score)
    except Exception as e:  # noqa: BLE001
        logger.warning("AI 预热失败: %s", exc_info=True)


async def _startup_warmup_task() -> None:
    """启动预热后台任务：等待今日热榜数据就绪后，用通用兴趣计算并写 AI 分类结果缓存。

    与前端默认视图（今日热榜）及 /warmup 路由使用完全一致的缓存键，
    使首个用户点击 AI 筛选时命中缓存、避免冷计算导致的长时间转圈。
    无 API Key / 无兴趣描述 / 无今日数据 / 已缓存或预热中时静默跳过。
    """
    if not _has_api_key():
        return
    if not GENERAL_PATH.exists() or not GENERAL_PATH.read_text(encoding="utf-8").strip():
        return

    interests = GENERAL_PATH.read_text(encoding="utf-8")
    af = _make_filter()
    interests_hash = af.compute_interests_hash(interests)
    min_score = _effective_min_score()
    today = datetime.now().strftime("%Y-%m-%d")

    titles = None
    for _ in range(4):  # 最多等 ~2 分钟让爬虫产出今日数据
        try:
            from app.integrations import TrendRadarReader
            from hot_content_bridge.config import BridgeConfig
            reader = TrendRadarReader(BridgeConfig.load())
            _, hotspots = reader.get_hotspots_with_articles(today)
        except Exception:  # noqa: BLE001
            hotspots = []
        titles = [
            {
                "title": h.get("title", ""),
                # 必须与前端 classifyTitles/warmup 发送的一致：platform_name || platform || groupName || ''
                "source": h.get("platform_name") or h.get("platform") or h.get("groupName") or "",
            }
            for h in (hotspots or [])
            if h.get("title")
        ]
        if titles:
            break
        await asyncio.sleep(30)

    if not titles:
        logger.info("AI 启动预热：等待 %s 热榜数据超时，交由前端预热处理", today)
        return

    titles_hash = _compute_titles_hash(titles)
    key = f"{interests_hash}|{titles_hash}|{min_score}"
    if key in _RESULTS_CACHE or key in _INFLIGHT:
        return

    await _warmup_run(interests, interests_hash, titles, titles_hash, min_score)
    logger.info("AI 启动预热完成（今日热榜 %d 条）", len(titles))


def trigger_startup_warmup() -> None:
    """在应用启动时注册 AI 筛选预热后台任务（不阻塞启动流程）。"""
    try:
        asyncio.create_task(_startup_warmup_task())
    except Exception as e:  # noqa: BLE001
        logger.warning("AI 启动预热任务注册失败（已忽略）: %s", e)
