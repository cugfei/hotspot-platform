# coding=utf-8
"""
MCP 工具集成框架 - 遵循 MCP (Model Context Protocol) 规范

提供工具注册、发现、调用和结果回传的完整实现。
支持动态注册新工具，并遵循 MCP 协议的 JSON-RPC 2.0 格式。
"""

import logging
import json
import os
import uuid
from typing import Dict, Any, List, Optional, Callable, Awaitable
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

logger = logging.getLogger(__name__)


class ToolStatus(str, Enum):
    """工具状态枚举"""

    ACTIVE = "active"
    INACTIVE = "inactive"
    ERROR = "error"


@dataclass
class ToolParameter:
    """MCP 工具参数定义

    遵循 JSON Schema 规范，用于描述工具的输入参数。
    """

    name: str
    type: str  # string, number, boolean, array, object
    description: str = ""
    required: bool = False
    default: Any = None
    enum: Optional[List[Any]] = None
    properties: Optional[Dict[str, Any]] = None  # 用于 object 类型


@dataclass
class MCPTool:
    """MCP 工具定义

    包含工具的元信息、参数 schema 和执行函数。
    """

    name: str
    description: str
    parameters: List[ToolParameter] = field(default_factory=list)
    handler: Optional[Callable[..., Awaitable[Dict[str, Any]]]] = None
    status: ToolStatus = ToolStatus.ACTIVE
    tags: List[str] = field(default_factory=list)
    version: str = "1.0.0"
    created_at: datetime = field(default_factory=datetime.now)
    error_message: Optional[str] = None

    def to_schema(self) -> Dict[str, Any]:
        """转换为 MCP 协议的 tool schema 格式

        Returns:
            符合 MCP 协议规范的工具 schema 字典
        """
        properties = {}
        required = []

        for param in self.parameters:
            prop_def: Dict[str, Any] = {
                "type": param.type,
                "description": param.description,
            }

            if param.enum:
                prop_def["enum"] = param.enum

            if param.default is not None:
                prop_def["default"] = param.default

            if param.properties:
                prop_def["properties"] = param.properties

            properties[param.name] = prop_def

            if param.required:
                required.append(param.name)

        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
            "status": self.status.value,
            "tags": self.tags,
            "version": self.version,
        }


class MCPToolRegistry:
    """
    MCP 工具注册表

    管理所有可用工具的注册、发现和调用。
    采用单例模式，全局共享工具实例。
    """

    _instance: Optional["MCPToolRegistry"] = None
    _tools: Dict[str, MCPTool] = {}

    def __new__(cls) -> "MCPToolRegistry":
        """单例模式实现"""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialize()
        return cls._instance

    def _initialize(self):
        """初始化工具注册表"""
        self._tools: Dict[str, MCPTool] = {}
        self._initialized = False
        logger.info("MCP 工具注册表已初始化")

    def register_tool(self, tool: MCPTool) -> bool:
        """
        注册新工具

        Args:
            tool: MCPTool 实例

        Returns:
            注册是否成功
        """
        if tool.name in self._tools:
            logger.warning(f"工具 '{tool.name}' 已存在，将被覆盖")
            # 更新现有工具而不是替换，保留状态信息
            existing = self._tools[tool.name]
            existing.handler = tool.handler
            existing.description = tool.description
            existing.parameters = tool.parameters
            existing.version = tool.version
            existing.error_message = None
            existing.status = ToolStatus.ACTIVE
            logger.info(f"工具 '{tool.name}' 已更新")
            return True

        self._tools[tool.name] = tool
        logger.info(f"工具 '{tool.name}' 已注册成功")
        return True

    def unregister_tool(self, name: str) -> bool:
        """
        注销工具

        Args:
            name: 工具名称

        Returns:
            注销是否成功
        """
        if name in self._tools:
            del self._tools[name]
            logger.info(f"工具 '{name}' 已注销")
            return True
        logger.warning(f"工具 '{name}' 不存在")
        return False

    def get_tool(self, name: str) -> Optional[MCPTool]:
        """
        获取工具实例

        Args:
            name: 工具名称

        Returns:
            MCPTool 实例或 None
        """
        return self._tools.get(name)

    def list_tools(
        self,
        status: Optional[ToolStatus] = None,
        tags: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """
        列出所有工具（支持过滤）

        Args:
            status: 按状态过滤
            tags: 按标签过滤（任一匹配）

        Returns:
            工具 schema 列表
        """
        tools = []

        for tool in self._tools.values():
            # 状态过滤
            if status and tool.status != status:
                continue

            # 标签过滤
            if tags and not any(tag in tool.tags for tag in tags):
                continue

            tools.append(tool.to_schema())

        return tools

    async def invoke_tool(
        self,
        name: str,
        arguments: Dict[str, Any],
        call_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        调用工具

        遵循 MCP 协议的调用格式，返回标准化的响应。

        Args:
            name: 工具名称
            arguments: 参数字典
            call_id: 调用 ID（用于追踪）

        Returns:
            MCP 协议格式的响应 {
                "success": bool,
                "result": Any,
                "error": Optional[str],
                "call_id": str,
                "tool_name": str,
                "timestamp": str
            }
        """
        if not call_id:
            call_id = str(uuid.uuid4())

        tool = self.get_tool(name)

        if not tool:
            return {
                "success": False,
                "result": None,
                "error": f"工具 '{name}' 未找到",
                "call_id": call_id,
                "tool_name": name,
                "timestamp": datetime.now().isoformat(),
            }

        if tool.status != ToolStatus.ACTIVE:
            return {
                "success": False,
                "result": None,
                "error": f"工具 '{name}' 当前不可用: {tool.error_message or '状态异常'}",
                "call_id": call_id,
                "tool_name": name,
                "timestamp": datetime.now().isoformat(),
            }

        if not tool.handler:
            return {
                "success": False,
                "result": None,
                "error": f"工具 '{name}' 缺少执行处理器",
                "call_id": call_id,
                "tool_name": name,
                "timestamp": datetime.now().isoformat(),
            }

        try:
            # 参数验证
            validated_args = self._validate_arguments(tool, arguments)

            # 执行工具
            result = await tool.handler(**validated_args)

            return {
                "success": True,
                "result": result,
                "error": None,
                "call_id": call_id,
                "tool_name": name,
                "timestamp": datetime.now().isoformat(),
            }

        except Exception as e:
            logger.error(f"工具 '{name}' 调用失败: {e}", exc_info=True)
            return {
                "success": False,
                "result": None,
                "error": f"工具执行错误: {str(e)}",
                "call_id": call_id,
                "tool_name": name,
                "timestamp": datetime.now().isoformat(),
            }

    def _validate_arguments(
        self,
        tool: MCPTool,
        arguments: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        验证并规范化工具参数

        Args:
            tool: 工具实例
            arguments: 原始参数

        Returns:
            验证后的参数字典

        Raises:
            ValueError: 参数验证失败
        """
        validated = {}
        errors = []

        for param in tool.parameters:
            value = arguments.get(param.name)

            # 必填检查
            if param.required and value is None:
                if param.default is not None:
                    value = param.default
                else:
                    errors.append(f"缺少必填参数: {param.name}")
                    continue

            # 类型检查（基本验证）
            if value is not None:
                expected_type = param.type
                actual_type = type(value).__name__

                # 类型映射（Python -> JSON Schema）
                type_mapping = {
                    "string": ("str",),
                    "number": ("int", "float"),
                    "boolean": ("bool",),
                    "array": ("list",),
                    "object": ("dict",),
                }

                allowed_types = type_mapping.get(expected_type, (expected_type,))
                if actual_type not in allowed_types:
                    # 尝试类型转换
                    try:
                        if expected_type == "string":
                            value = str(value)
                        elif expected_type == "number":
                            value = float(value) if "." in str(value) else int(value)
                        elif expected_type == "boolean":
                            value = bool(value)
                    except (ValueError, TypeError):
                        errors.append(f"参数 '{param.name}' 类型错误: 期望 {expected_type}, 实际 {actual_type}")

            # 枚举值检查
            if param.enum and value is not None and value not in param.enum:
                errors.append(f"参数 '{param.name}' 值不在允许范围内: {param.enum}")

            validated[param.name] = value

        if errors:
            raise ValueError(f"参数验证失败: {'; '.join(errors)}")

        return validated

    def get_stats(self) -> Dict[str, Any]:
        """
        获取工具统计信息

        Returns:
            统计数据字典
        """
        total = len(self._tools)
        active = sum(1 for t in self._tools.values() if t.status == ToolStatus.ACTIVE)
        inactive = sum(1 for t in self._tools.values() if t.status == ToolStatus.INACTIVE)
        error = sum(1 for t in self._tools.values() if t.status == ToolStatus.ERROR)

        # 统计标签分布
        tag_counts: Dict[str, int] = {}
        for tool in self._tools.values():
            for tag in tool.tags:
                tag_counts[tag] = tag_counts.get(tag, 0) + 1

        return {
            "total_tools": total,
            "by_status": {
                "active": active,
                "inactive": inactive,
                "error": error,
            },
            "tags": tag_counts,
            "tool_names": list(self._tools.keys()),
        }


# 全局单例
registry = MCPToolRegistry()


def register_builtin_tools():
    """
    注册内置工具集

    在应用启动时调用，注册平台核心功能作为 MCP 工具。
    """
    from app.services.mcp_tools import (
        search_hotspots_handler,
        get_article_detail_handler,
        get_trending_keywords_handler,
        get_platform_stats_handler,
        knowledge_search_handler,
        rss_aggregate_handler,
    )

    # 1. 搜索热榜
    registry.register_tool(
        MCPTool(
            name="search_hotspots",
            description="搜索热榜数据，支持按日期、平台、关键词过滤",
            parameters=[
                ToolParameter(
                    name="date",
                    type="string",
                    description="查询日期 (YYYY-MM-DD)，不填则获取最新",
                    required=False,
                ),
                ToolParameter(
                    name="platform",
                    type="string",
                    description="平台ID筛选 (如 baidu, weibo, zhihu)",
                    required=False,
                ),
                ToolParameter(
                    name="keyword",
                    type="string",
                    description="关键词搜索",
                    required=False,
                ),
                ToolParameter(
                    name="limit",
                    type="number",
                    description="返回数量限制 (默认50)",
                    required=False,
                    default=50,
                ),
            ],
            handler=search_hotspots_handler,
            tags=["hotspots", "search", "read"],
        )
    )

    # 2. 获取文章详情
    registry.register_tool(
        MCPTool(
            name="get_article_detail",
            description="获取指定文章的详细内容",
            parameters=[
                ToolParameter(
                    name="article_id",
                    type="string",
                    description="文章ID",
                    required=True,
                ),
            ],
            handler=get_article_detail_handler,
            tags=["articles", "read", "detail"],
        )
    )

    # 3. 获取热门关键词
    registry.register_tool(
        MCPTool(
            name="get_trending_keywords",
            description="获取当前热门关键词和趋势",
            parameters=[
                ToolParameter(
                    name="date",
                    type="string",
                    description="查询日期 (YYYY-MM-DD)",
                    required=False,
                ),
                ToolParameter(
                    name="limit",
                    type="number",
                    description="返回数量限制 (默认20)",
                    required=False,
                    default=20,
                ),
            ],
            handler=get_trending_keywords_handler,
            tags=["keywords", "trends", "analysis"],
        )
    )

    # 4. 获取平台统计
    registry.register_tool(
        MCPTool(
            name="get_platform_stats",
            description="获取平台整体统计数据",
            parameters=[
                ToolParameter(
                    name="date_range",
                    type="string",
                    description="日期范围 (如 '2024-01-01,2024-01-07')",
                    required=False,
                ),
            ],
            handler=get_platform_stats_handler,
            tags=["stats", "analytics", "overview"],
        )
    )

    # 5. 知识库语义检索
    registry.register_tool(
        MCPTool(
            name="knowledge_search",
            description=(
                "基于项目知识库（热点/文章数据）的语义检索，用于回答知识类、事实类问题。"
                "当用户询问文章内容、事件详情、数据解读，或包含"
                "'是什么/为什么/怎么/如何/介绍/总结/分析/资料/根据/这篇/那篇/影响/区别'等意图时使用。"
            ),
            parameters=[
                ToolParameter(
                    name="query",
                    type="string",
                    description="用户的检索问题",
                    required=True,
                ),
                ToolParameter(
                    name="top_k",
                    type="number",
                    description="返回相关片段数量（默认5）",
                    required=False,
                    default=5,
                ),
                ToolParameter(
                    name="source",
                    type="string",
                    description="来源过滤：指定公众号名或平台名时，仅返回该来源的原文分块（用于精准限定检索范围）",
                    required=False,
                ),
                ToolParameter(
                    name="date_start",
                    type="string",
                    description="日期过滤起始（YYYY-MM-DD），仅返回该日期及之后的原文分块（用于「今天/今日/昨日」等）",
                    required=False,
                ),
                ToolParameter(
                    name="date_end",
                    type="string",
                    description="日期过滤截止（YYYY-MM-DD），仅返回该日期及之前的原文分块",
                    required=False,
                ),
                ToolParameter(
                    name="source_type",
                    type="string",
                    description="来源类型过滤：wechat（公众号）/ platform（平台热榜）/ hotspot（热榜快照）/ rss（RSS）/ featured（精选文章）/ analysis（AI 分析）",
                    required=False,
                ),
                ToolParameter(
                    name="sort_by",
                    type="string",
                    description="排序方式：relevance（默认，按向量相似度）或 heat（按综合热度分 heat_score 降序返回，配合 source_type=hotspot 用于『最热 N 条新闻』）",
                    required=False,
                ),
            ],
            handler=knowledge_search_handler,
            tags=["knowledge", "rag", "search"],
        )
    )

    # 6. RSS 订阅源聚合
    registry.register_tool(
        MCPTool(
            name="rss_aggregate",
            description=(
                "聚合 RSS 订阅源的最新文章，用于 RSS 内容的快速聚合、热点提取与智能问答。"
                "当用户要求聚合 RSS 订阅源、查看某 RSS 源的最新内容，或对 RSS 文章做总结/对比/"
                "热点提取时使用。指定 feed 时只返回该订阅源，否则聚合所有已启用订阅源。"
            ),
            parameters=[
                ToolParameter(
                    name="feed",
                    type="string",
                    description="指定 RSS 订阅源名称（如『少数派』『Hacker News』）；为空则聚合所有已启用订阅源",
                    required=False,
                ),
                ToolParameter(
                    name="limit",
                    type="number",
                    description="返回文章数量上限（默认30，最大100）",
                    required=False,
                    default=30,
                ),
            ],
            handler=rss_aggregate_handler,
            tags=["rss", "aggregate", "news"],
        )
    )

    # 7. 实时抓取（live_fetch）：用户问「最新/刚发生/实时」时，聚合最新 RSS + 当日热榜，
    #    可选经 crawl4ai 实时抓取指定 URL（需配置 LIVE_CRAWL=1）。保证回答新鲜度。
    registry.register_tool(
        MCPTool(
            name="live_fetch",
            description=(
                "实时获取最新内容：当用户要求『最新/刚刚/实时/现在/刚发生』的新闻或指定 URL 的"
                "实时内容时使用。聚合所有启用 RSS 订阅源的最新文章 + 当日热榜快照；若提供 url 且"
                "开启实时抓取（环境变量 LIVE_CRAWL=1），则用 crawl4ai 实时抓取该 URL 正文。"
            ),
            parameters=[
                ToolParameter(
                    name="url",
                    type="string",
                    description="可选，指定要实时抓取的网页 URL（需服务端开启 LIVE_CRAWL）",
                    required=False,
                ),
                ToolParameter(
                    name="limit",
                    type="number",
                    description="RSS 聚合文章数量上限（默认20，最大100）",
                    required=False,
                    default=20,
                ),
            ],
            handler=live_fetch_handler,
            tags=["live", "real-time", "news", "fetch"],
        )
    )

    logger.info(f"已注册 {len(registry._tools)} 个内置工具")


async def knowledge_search_handler(
    query: str,
    top_k: int = 5,
    source: str | None = None,
    date_start: str | None = None,
    date_end: str | None = None,
    source_type: str | None = None,
    sort_by: str | None = None,
) -> Dict[str, Any]:
    """
    知识库语义检索处理器

    调用本地 RAG 检索服务（rag_service），基于项目热点/文章数据做向量检索，
    供智慧助手回答知识类、事实类问题。
    """
    import os
    import httpx

    # 参数兜底：工具框架在参数缺省时会传入 None，需防止 null 触发 422
    if not query:
        query = ""
    try:
        top_k = int(top_k) if top_k else 5
    except (TypeError, ValueError):
        top_k = 5

    payload = {"query": query, "top_k": top_k}
    # 来源过滤（如指定公众号名）：透传给 RAG 服务，仅返回该来源的原文分块
    if source:
        payload["source"] = source
    # 日期过滤
    if date_start:
        payload["date_start"] = date_start
    if date_end:
        payload["date_end"] = date_end
    # 来源类型过滤
    if source_type:
        payload["source_type"] = source_type
    # 排序方式：heat（按综合热度分 heat_score 降序）/ relevance（默认，按向量相似度）
    if sort_by:
        payload["sort_by"] = sort_by

    # ===== MaxKB 分支（环境变量 KB_USE_MAXKB=1 时启用，零风险可回滚）=====
    # 方案B：直接调用 MaxKB 智能体 /chat，由 MaxKB 完成「检索知识库 + 生成答案」，
    # 返回的 maxkb_answer 即为最终答案，上层 assistant_service 优先采用，不再二次 LLM 生成。
    # 返回结构与原 rag_service 兼容（results 含引用分段供 sources 渲染）。
    maxkb_active = False
    if os.environ.get("KB_USE_MAXKB", "").strip() in ("1", "true", "True", "yes"):
        try:
            from kb_services.maxkb_adapter import maxkb_retrieval

            logger.info("[KB] 使用 MaxKB 作为检索底座 (KB_USE_MAXKB=1, mode=chat)")
            maxkb_data = await maxkb_retrieval(query=query, top_k=top_k, mode="chat")
            # 来源/日期/类型过滤透传：首版先在 adapter 内以 query 整体检索，
            # 后续可在 adapter 增强 source/date 维度过滤。
            data = maxkb_data
            maxkb_active = True
        except Exception as e:  # noqa: BLE001
            logger.error("[KB] MaxKB 检索异常，回退 rag_service: %s", e)
            # 异常时不阻塞，置回 False 走下方原 rag_service 路径兜底（保证可用性）。

    if not maxkb_active:
        rag_url = os.environ.get("KB_RAG_URL", "http://127.0.0.1:8005/kb/search")

        async def _search(p: dict) -> dict:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(rag_url, json=p)
            resp.raise_for_status()
            return resp.json()

        try:
            data = await _search(payload)
        except Exception as e:  # noqa: BLE001
            logger.error(f"知识库检索失败: {e}")
            data = {"results": [], "query": query, "count": 0, "error": str(e)}

    # 日期范围过滤 + 空结果：回退到近 7 天并标记
    date_filtered = bool(date_start or date_end)
    if date_filtered and not data.get("results"):
        logger.warning("日期过滤检索为空(date_start=%s, date_end=%s)，回退到近7天", date_start, date_end)
        try:
            from datetime import datetime, timedelta

            fallback_end = date_end or date_start or datetime.now().strftime("%Y-%m-%d")
            fallback_start = (datetime.strptime(fallback_end[:10], "%Y-%m-%d") - timedelta(days=7)).strftime("%Y-%m-%d")
            fallback_payload = {"query": query, "top_k": top_k}
            if source:
                fallback_payload["source"] = source
            if source_type:
                fallback_payload["source_type"] = source_type
            if sort_by:
                fallback_payload["sort_by"] = sort_by
            fallback_payload["date_start"] = fallback_start
            fallback_payload["date_end"] = fallback_end
            fallback_data = await _search(fallback_payload)
            if fallback_data.get("results"):
                fallback_data["date_fallback"] = True
                fallback_data["date_range"] = {"start": fallback_start, "end": fallback_end, "original": date_start or ""}
                # 显式降级标记：供上层在答案中如实声明，避免用旧数据冒充用户要求的时间段
                fallback_data["degraded"] = True
                fallback_data["degrade_reason"] = f"您指定的时间范围（{date_start or ''}~{date_end or ''}）内没有数据，已改为检索 {fallback_start} 至 {fallback_end}"
                return fallback_data
        except Exception as e:  # noqa: BLE001
            logger.error(f"知识库日期回退检索失败: {e}")

    # 来源过滤为空时回退：去掉 source 重新检索。避免「指定信源尚未入库 / 名称微差」
    # 直接返回空而触发"暂未检索到"——回退至少让用户拿到其它来源的相关资料。
    if source and not data.get("results"):
        logger.warning("来源过滤检索为空(source=%s)，回退为无过滤检索", source)
        try:
            fallback_payload = {"query": query, "top_k": top_k}
            if date_start:
                fallback_payload["date_start"] = date_start
            if date_end:
                fallback_payload["date_end"] = date_end
            if source_type:
                fallback_payload["source_type"] = source_type
            if sort_by:
                fallback_payload["sort_by"] = sort_by
            fallback = await _search(fallback_payload)
            if fallback.get("results"):
                # 显式降级标记（可信度关键）：
                # 用户问「某公众号对X的分析」，若该号未入库，静默返回其它来源
                # 会让用户误以为这就是该号的观点。必须让上层如实声明。
                fallback["degraded"] = True
                fallback["source_fallback"] = True
                fallback["requested_source"] = source
                fallback["degrade_reason"] = f"知识库中未找到来源「{source}」的相关内容，以下为其它来源的相关资料"
                return fallback
        except Exception as e:  # noqa: BLE001
            logger.error(f"知识库回退检索失败: {e}")

    # 语义检索(relevance)为空时自动降级到热度排序(heat)。
    # 解决"问『最热/最新/有什么新闻』这类非语义匹配问题被判定为暂未检索到"。
    # 仅当 1) 未显式指定 sort_by（用户/LLM 没要求特定排序）
    #     2) 未指定 source_type（避免覆盖热点专题等场景）
    #     3) 默认 relevance 模式确实返回空
    # 时触发；兜底成功后附加 heat_fallback=True 让上层感知降级。
    if not data.get("results") and not sort_by and not source_type:
        logger.info(
            "知识库 relevance 检索为空(query=%r)，自动降级到 sort_by=heat",
            query,
        )
        try:
            heat_payload = {"query": query, "top_k": top_k, "sort_by": "heat"}
            heat_data = await _search(heat_payload)
            if heat_data.get("results"):
                heat_data["heat_fallback"] = True
                heat_data["degraded"] = True
                heat_data["degrade_reason"] = "未检索到与您问题语义直接相关的内容，以下为知识库中热度较高的资讯供参考"
                return heat_data
        except Exception as e:  # noqa: BLE001
            logger.error(f"知识库 heat 兜底检索失败: {e}")

    data = _annotate_data_freshness(data, date_start=date_start, date_end=date_end)
    # 降级可观测：统计各类降级触发率，用于评估检索链路健康度
    if data.get("degraded"):
        logger.info(
            "[KB-DEGRADE] type=%s query=%r reason=%s",
            "source" if data.get("source_fallback") else "heat" if data.get("heat_fallback") else "date" if data.get("date_fallback") else "other",
            (query or "")[:60],
            data.get("degrade_reason", ""),
        )
    if data.get("data_stale"):
        logger.info(
            "[KB-STALE] query=%r lag_days=%s latest=%s",
            (query or "")[:60],
            data.get("data_lag_days"),
            (data.get("data_date_range") or {}).get("latest"),
        )
    return data


def _annotate_data_freshness(
    data: Dict[str, Any],
    date_start: str | None = None,
    date_end: str | None = None,
) -> Dict[str, Any]:
    """标注检索结果的实际数据日期覆盖，供上层如实声明数据截止日。

    背景：知识库各数据源更新节奏不一（RSS 每日更新、热榜与公众号可能滞后数天）。
    当用户询问「今天/最近」而库内最新数据已滞后时，必须明确告知实际截止日期，
    而不是拿旧数据冒充当日内容作答。
    """
    from datetime import datetime as _dt

    results = data.get("results") or []
    if not results:
        return data

    dates = sorted(d for d in ((r.get("date") or "").strip()[:10] for r in results) if d)
    if not dates:
        return data

    latest = dates[-1]
    data["data_date_range"] = {"earliest": dates[0], "latest": latest}

    try:
        today = _dt.now().strftime("%Y-%m-%d")
        lag_days = (_dt.strptime(today, "%Y-%m-%d") - _dt.strptime(latest, "%Y-%m-%d")).days
    except Exception:  # noqa: BLE001
        return data

    data["data_lag_days"] = lag_days
    # 用户未指定时间范围却问到时效性内容时，滞后超过 1 天即需声明
    if lag_days > 1 and not (date_start or date_end):
        data["data_stale"] = True
        data["data_stale_notice"] = f"知识库中该主题的最新数据截止到 {latest}（距今 {lag_days} 天），暂无更新的内容"
    return data


async def rss_aggregate_handler(
    feed: str | None = None,
    limit: int = 30,
) -> Dict[str, Any]:
    """聚合 RSS 订阅源文章：从平台数据库读取最新 RSS 文章，供热点提取与智能问答。

    与 knowledge_search（向量检索）不同，本工具直接读取 RSS 订阅源已爬取的文章，
    适合「聚合我所有 RSS 源」「RSS 源『X』最近的内容」这类明确指向 RSS 的提问，
    保证严格、稳定地返回指定订阅源的最新内容，不依赖向量召回。
    """
    try:
        limit = int(limit) if limit else 30
    except (TypeError, ValueError):
        limit = 30
    limit = max(1, min(limit, 100))

    try:
        from hot_content_bridge.config import BridgeConfig

        db_path = BridgeConfig.load().data_dir / "hotspot_platform.db"
    except Exception as e:  # noqa: BLE001
        logger.error("RSS 聚合：获取数据库路径失败: %s", e)
        return {"feeds": [], "articles": [], "count": 0, "error": str(e)}

    if not db_path.exists():
        return {"feeds": [], "articles": [], "count": 0, "error": "RSS 数据库不存在"}

    try:
        import sqlite3

        c = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
        feeds = [r[0] for r in c.execute("SELECT name FROM rss_feeds WHERE enabled=1 ORDER BY name")]
        sql = "SELECT a.id, a.title, a.url, a.summary, a.content, a.publish_time, f.name FROM rss_articles a JOIN rss_feeds f ON f.id=a.feed_id WHERE f.enabled=1"
        params: list = []
        if feed:
            sql += " AND f.name = ?"
            params.append(feed)
        sql += " ORDER BY a.publish_time DESC LIMIT ?"
        params.append(limit)
        rows = c.execute(sql, params).fetchall()
        c.close()
    except Exception as e:  # noqa: BLE001
        logger.error("RSS 聚合查询失败: %s", e)
        return {"feeds": feeds, "articles": [], "count": 0, "error": str(e)}

    articles = []
    for aid, title, url, summary, content, pub, fname in rows:
        text = " ".join((content or "").split()) or (summary or "")
        snippet = (text[:220] + "…") if len(text) > 220 else text
        articles.append(
            {
                "id": aid,
                "title": title or "未命名",
                "url": url or "",
                "summary": snippet,
                "feed": fname,
                "source": fname,
                "publish_time": str(pub)[:19] if pub else "",
            }
        )
    return {"feeds": feeds, "articles": articles, "count": len(articles), "feed": feed}


async def live_fetch_handler(
    url: str | None = None,
    limit: int = 20,
) -> Dict[str, Any]:
    """实时抓取处理器：聚合最新 RSS + 当日热榜；可选实时抓取指定 URL。

    设计目标：解决「知识库陈旧/不全」中的「实时性」诉求。
    - 始终聚合 RSS 最新文章（rss_aggregate 已是最新抓取）；
    - 叠加当日热榜（search_hotspots 最新日期）；
    - 若提供 url 且环境变量 LIVE_CRAWL=1，则用 crawl4ai 实时抓取该 URL 正文，
      保证拿到"刚刚发生"的内容。
    """
    try:
        limit = int(limit) if limit else 20
    except (TypeError, ValueError):
        limit = 20
    limit = max(1, min(limit, 100))

    result: Dict[str, Any] = {
        "live": True,
        "fetched_at": datetime.now().isoformat(),
        "rss": [],
        "hotspots": [],
        "url_content": None,
        "count": 0,
    }

    # 1) 实时聚合 RSS 最新文章
    try:
        rss = await rss_aggregate_handler(limit=limit)
        result["rss"] = rss.get("articles", [])
    except Exception as e:  # noqa: BLE001
        logger.warning("live_fetch RSS 聚合失败: %s", e)

    # 2) 叠加当日热榜
    try:
        hs = await search_hotspots_handler(limit=min(limit, 20))
        result["hotspots"] = hs.get("items", [])
    except Exception as e:  # noqa: BLE001
        logger.warning("live_fetch 热榜获取失败: %s", e)

    # 3) 可选：实时抓取指定 URL（需开启 LIVE_CRAWL）
    if url and os.environ.get("LIVE_CRAWL") == "1":
        try:
            import asyncio

            md = await asyncio.wait_for(_crawl_url(url), timeout=30)
            result["url_content"] = md
        except Exception as e:  # noqa: BLE001
            logger.warning("live_fetch 实时抓取 %s 失败: %s", url, e)
            result["url_error"] = str(e)

    result["count"] = len(result["rss"]) + len(result["hotspots"]) + (1 if result.get("url_content") else 0)
    return result


async def _crawl_url(url: str) -> str:
    """用 crawl4ai 抓取 URL 返回 markdown 正文（best-effort）。

    抓取前先经过统一出站 SSRF 校验（仅 http/https 且解析 IP 必须为公网地址）。
    """
    from app.core.outbound import validate_outbound_url_async

    safe_url = await validate_outbound_url_async(url)

    from crawl4ai import AsyncWebCrawler

    async with AsyncWebCrawler() as crawler:
        res = await crawler.arun(url=safe_url)
        markdown = getattr(res, "markdown", "")
        return str(markdown) if markdown else ""


# ========== 内置工具处理器实现 ==========


def _format_datetime_from_crawl(date_str: str | None, crawl_time: str | None) -> str:
    """
    将日期 + crawl_time("HH-MM") 格式化为完整日期时间字符串

    Args:
        date_str: "YYYY-MM-DD" 格式日期
        crawl_time: "HH-MM" 或 "HH:MM" 格式时间

    Returns:
        "YYYY-MM-DD HH:MM:00" 格式字符串
    """
    if not crawl_time:
        return date_str or ""
    clean_time = crawl_time.replace("-", ":")
    if len(clean_time) == 5 and clean_time.count(":") == 1:
        clean_time += ":00"
    if date_str:
        return f"{date_str} {clean_time}"
    return clean_time


# 关键词抽取停用词：交易所/板块后缀、纯功能词、通用量词等，
# 这些词出现频次高但不构成「热门话题」，需剔除。
_KW_STOPWORDS = {
    "sz",
    "sh",
    "hk",
    "us",
    "bk",
    "a股",
    "港股",
    "美股",
    "今日",
    "今天",
    "昨日",
    "最新",
    "曝光",
    "回应",
    "通报",
    "官方",
    "网友",
    "记者",
    "报道",
    "消息",
    "发布",
    "表示",
    "称",
    "已经",
    "可能",
    "或将",
    "为什么",
    "怎么",
    "如何",
    "什么",
    "哪些",
    "这个",
    "那个",
    "我们",
    "自己",
    "一个",
    "一位",
    "一名",
    "多个",
    "亿元",
    "万元",
    "同比",
    "环比",
    # 日期/时间残片（滑窗会从「8月12日」切出「月日」这类无意义组合）
    "月日",
    "年月",
    "日电",
    "上午",
    "下午",
    "凌晨",
    "时分",
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "you",
    "are",
    "not",
    "pro",
    "max",
    "app",
    "ai",
}


def _extract_title_terms(title: str) -> List[str]:
    """从热榜标题中抽取候选话题词（无第三方分词依赖）。

    中文：按 2-4 字滑窗生成候选词块（在缺少分词器时，这是召回真实话题词
    如「郭兰英」「油价」的可行做法）；英文/数字混合：按单词切分。
    过滤停用词、纯数字、年份与长度异常的词。
    """
    import re as _re

    terms: List[str] = []
    # 先按非文字字符切成片段
    for seg in _re.split(r"[^\u4e00-\u9fffA-Za-z0-9]+", str(title)):
        if not seg:
            continue
        # 英文/数字词
        if _re.fullmatch(r"[A-Za-z0-9]+", seg):
            low = seg.lower()
            if (
                len(low) >= 2
                and not low.isdigit()  # 排除纯数字（含 2026 这类年份）
                and low not in _KW_STOPWORDS
            ):
                terms.append(seg)
            continue
        # 中文片段：2-4 字滑窗
        han = "".join(_re.findall(r"[\u4e00-\u9fff]+", seg))
        if len(han) < 2:
            continue
        for n in (2, 3, 4):
            for i in range(len(han) - n + 1):
                w = han[i : i + n]
                if w not in _KW_STOPWORDS:
                    terms.append(w)
    return terms


def _clean_markdown_snippet(md: Optional[str], limit: int = 160) -> str:
    """将抓取到的 markdown 正文首段清洗为可直接展示的纯文本摘要。

    热榜条目的 markdown 开头常含图片、链接、标题符号与导航残留，直接截断会得到
    「![](https://…)」这类无意义内容。这里做保守清洗：剥离图片/链接语法与标记符，
    丢弃过短的噪声行，取第一段可读文本。
    """
    if not md:
        return ""
    import re as _re

    text = str(md)
    # 图片 ![alt](url) 整体丢弃；链接 [text](url) 保留可读文字
    text = _re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = _re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    # 行首标题/引用/列表符号与强调符
    text = _re.sub(r"(?m)^\s{0,3}(#{1,6}|>|[-*+]|\d+\.)\s*", " ", text)
    text = text.replace("*", "").replace("`", "").replace("__", "")
    # 抓取器残留的字段标签与文章 ID（如「摘要：」「20260811A0C07W00」），
    # 这些不是正文内容，会挤占有效摘要长度
    text = _re.sub(r"(?m)^\s*(摘要|简介|导读|正文|来源|作者)\s*[:：]\s*", " ", text)
    text = _re.sub(r"\b\d{8}[A-Z0-9]{6,}\b", " ", text)

    # 逐行挑选第一段有实义的文本（过滤纯符号、超短导航行）
    parts: List[str] = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if len(line) < 8:
            continue
        if not _re.search(r"[\u4e00-\u9fffA-Za-z]", line):
            continue
        parts.append(line)
        if sum(len(p) for p in parts) >= limit:
            break

    snippet = " ".join(parts).strip()
    if not snippet:
        return ""
    return (snippet[:limit] + "…") if len(snippet) > limit else snippet


def _normalize_event_title(title: str) -> str:
    """把标题归一化为「事件指纹」，用于识别跨平台重复报道的同一事件。

    统一全角/半角标点、去掉空白与常见修饰性符号，使
    「“人民艺术家”郭兰英逝世，享年97岁」与「“人民艺术家”郭兰英逝世 享年97岁」
    归一到同一指纹。
    """
    if not title:
        return ""
    import re as _re

    t = str(title)
    # 去掉各类引号、括号、分隔标点与空白
    t = _re.sub(r"[\s，。、；；：:！!？?—\-－_·•｜|/\\\"'“”‘’《》〈〉（）()\[\]【】]+", "", t)
    return t.lower()


def _dedup_hotspot_events(hotspots: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """合并跨平台重复报道的同一事件，保留热度最高者为代表。

    判定策略（保守，避免误合并不同事件）：
    1) 归一化标题完全相同；
    2) 或归一化标题互为前缀且较短者长度 >= 10（如「X逝世」与「X逝世享年97岁」）。

    输入需已按热度降序排列，因此首次出现的即为该事件的最高热度代表。
    被合并条目的平台名记录到代表条目的 `_also_on`。
    """
    if not hotspots:
        return hotspots

    kept: List[Dict[str, Any]] = []
    fingerprints: List[str] = []

    for item in hotspots:
        fp = _normalize_event_title(item.get("title") or "")
        if not fp:
            kept.append(item)
            fingerprints.append("")
            continue

        dup_idx = None
        for i, seen in enumerate(fingerprints):
            if not seen:
                continue
            if seen == fp:
                dup_idx = i
                break
            shorter, longer = (fp, seen) if len(fp) < len(seen) else (seen, fp)
            if len(shorter) >= 10 and longer.startswith(shorter):
                dup_idx = i
                break

        if dup_idx is None:
            kept.append(item)
            fingerprints.append(fp)
        else:
            rep = kept[dup_idx]
            plat = item.get("platform_name") or item.get("platform_id") or ""
            if plat:
                also = rep.setdefault("_also_on", [])
                if plat not in also:
                    also.append(plat)
            # 代表条目缺摘要时，用重复条目的摘要补齐
            if not rep.get("md_head") and item.get("md_head"):
                rep["md_head"] = item["md_head"]

    return kept


def _find_available_dates(reader) -> List[str]:
    """
    从 reader 的 news 目录中找到所有可用日期（从新到旧排序）

    Returns:
        ["YYYY-MM-DD", ...] 按日期降序排列
    """
    import re

    news_dir = reader.data_dir / "news"
    if not news_dir.exists():
        return []
    dates = []
    for db_file in news_dir.glob("*.db"):
        m = re.match(r"^(\d{4}-\d{2}-\d{2})\.db$", db_file.name)
        if m:
            dates.append(m.group(1))
    dates.sort(reverse=True)
    return dates


async def search_hotspots_handler(
    date: Optional[str] = None,
    platform: Optional[str] = None,
    keyword: Optional[str] = None,
    limit: int = 50,
) -> Dict[str, Any]:
    """
    搜索热榜处理器 - 支持中文平台名称匹配和智能日期处理
    """
    # 参数兜底：工具框架在参数缺省时会传入 None
    try:
        limit = int(limit) if limit is not None else 50
    except (TypeError, ValueError):
        limit = 50

    from app.integrations import TrendRadarReader
    from hot_content_bridge.config import BridgeConfig
    from collections import Counter

    cfg = BridgeConfig.load()
    reader = TrendRadarReader(cfg)

    # 获取热榜数据
    hotspots = []
    latest_crawl = None
    date_queried = date
    date_fallback = False
    original_date = date
    resolved_date = date  # 实际使用的日期

    if date:
        # 严格当天口径：指定日期时仅在该日期的数据库确实存在时才返回数据；
        # 若当天无数据，则如实返回空（不再回退到最新/多日期混合），避免跨日期
        # 数据污染导致「今日最热」答非所问。
        available_dates = _find_available_dates(reader)
        if date in available_dates:
            latest_crawl_from_date, hotspots_from_date = reader.get_hotspots_with_articles(date)
            if hotspots_from_date:
                hotspots = hotspots_from_date
                latest_crawl = _format_datetime_from_crawl(date, latest_crawl_from_date)
        # 当天无库：保持 hotspots 为空，并在结果中标注 empty/date_none，由上层统一提示「今日暂无热榜」。
    else:
        # 没有指定日期：默认使用最新可用日期的数据
        available_dates = _find_available_dates(reader)
        if available_dates:
            latest_date = available_dates[0]
            resolved_date = latest_date
            latest_crawl_from_date, hotspots_from_date = reader.get_hotspots_with_articles(latest_date)
            if hotspots_from_date:
                hotspots = hotspots_from_date
                latest_crawl = _format_datetime_from_crawl(latest_date, latest_crawl_from_date)
        # 如果上面没成功，才用聚合数据回退
        if not hotspots:
            hotspots, _date_dist = reader.get_all_hotspots_with_articles()
            if hotspots:
                for item in hotspots[:5]:
                    if item.get("_crawl_time_full"):
                        latest_crawl = item["_crawl_time_full"]
                        break

    # 平台过滤 - 支持中文名和platform_id匹配
    if platform:
        if isinstance(platform, list):
            platform = platform[0] if platform else None
        if platform:
            platform_lower = str(platform).lower().strip()

        def _filter_by_platform(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            """对给定的热榜列表进行平台过滤"""
            filtered = []
            for h in items:
                platform_id = (h.get("platform_id") or "").lower()
                platform_name = (h.get("platform_name") or "").lower()

                # 精确匹配优先
                if platform_id == platform_lower or platform_name == platform_lower:
                    filtered.append(h)
                    continue

                # 模糊匹配：平台名包含查询词或查询词包含平台名
                if platform_lower in platform_name or platform_name in platform_lower:
                    filtered.append(h)
                    continue

                # 关键词包含匹配（例如 "财联社" 匹配 "财联社热门"）
                if any(
                    p in platform_name
                    for p in [
                        "财联社",
                        "cls",
                        "澎湃",
                        "thepaper",
                        "凤凰",
                        "ifeng",
                        "华尔街",
                        "wallstreetcn",
                        "百度",
                        "baidu",
                        "微博",
                        "weibo",
                        "知乎",
                        "zhihu",
                        "抖音",
                        "douyin",
                        "bilibili",
                        "b站",
                        "头条",
                        "今日",
                        "贴吧",
                    ]
                ):
                    # 检查用户输入的关键词是否匹配
                    if any(kw in platform_name for kw in platform_lower.split()):
                        filtered.append(h)
                        continue

            # 如果没有精确匹配结果，尝试更宽松的关键词匹配
            if not filtered:
                for h in items:
                    platform_name = (h.get("platform_name") or "").lower()
                    if platform_lower in platform_name:
                        filtered.append(h)
            return filtered

        # 先在当前查询结果中过滤
        hotspots = _filter_by_platform(hotspots)

        # 若指定了日期且当天无该平台数据：严格当天口径下不再跨日期回退，
        # 保持空结果（由上层提示「当日该平台暂无热榜」）。
        # 仅当未指定日期（默认最新）时才允许回退到聚合数据。
        if not hotspots and not date:
            all_hotspots, _ = reader.get_all_hotspots_with_articles()
            if all_hotspots:
                fallback_filtered = _filter_by_platform(all_hotspots)
                if fallback_filtered:
                    hotspots = fallback_filtered
                    date_fallback = True
                    resolved_date = "多日期"
                    # 更新 latest_crawl：取聚合数据中最新的
                    for item in fallback_filtered[:5]:
                        if item.get("_crawl_time_full"):
                            latest_crawl = item["_crawl_time_full"]
                            break

    # 关键词搜索
    if keyword:
        keyword_lower = keyword.lower().strip()
        hotspots = [h for h in hotspots if keyword_lower in h.get("title", "").lower()]

    # 跨平台排序：已交由底层 get_hotspots_with_articles 按综合热度分（heat_score）降序完成
    # （复用 trendRadar.calculate_news_weight，跨平台可比，不再以 platform_id 决定先后）。
    # 因此此处不再做平台轮转交错；平台多样性仅在 heat_score 完全并列时作为底层 tie-break 生效。

    # 同一事件跨平台去重：多个平台常同时上榜同一事件（如同一讣告在腾讯/澎湃各占一条），
    # 若不合并，用户要的「最热 10 条」会被重复事件挤占，实际有效信息不足 10 条。
    # 保留热度最高的那条为代表，并记录其余平台，供渲染层展示「多平台同时在榜」。
    hotspots = _dedup_hotspot_events(hotspots)

    # 限制数量（在去重之后截取，确保返回的 N 条是 N 个不同事件）
    hotspots = hotspots[:limit]

    # 格式化返回数据
    items = []
    for item in hotspots:
        items.append(
            {
                "id": item.get("news_item_id") or item.get("id"),
                "title": item.get("title"),
                "platform": item.get("platform_name") or item.get("platform_id"),
                "rank": item.get("rank"),
                "url": item.get("url_norm"),
                "trend": _calculate_trend(item.get("rank_history", [])),
                "heat_score": item.get("heat_score"),
                "fetched_at": item.get("_crawl_time_full") or item.get("last_crawl_time"),
                # 正文摘要：支撑「简要说明每条的核心内容」这类要求。
                "summary": _clean_markdown_snippet(item.get("md_head"), limit=160),
                # 同一事件的其它上榜平台（去重时合并而来）
                "also_on": item.get("_also_on") or [],
            }
        )

    result = {
        "total": len(items),
        "items": items,
        "query": {
            "date": original_date,
            "platform": platform,
            "keyword": keyword,
        },
        "latest_crawl": latest_crawl,
    }
    if date_fallback:
        result["query"]["date_fallback"] = True
        result["query"]["resolved_date"] = resolved_date

    # 严格当天口径：指定了日期但当天确实无热榜数据，标注 empty 让上层统一提示
    # 「今日暂无热榜数据」，不复述其他日期的榜。
    # 注意：仅当"当天无原始热榜"时设置；若当天有数据但被 platform/keyword 过滤
    # 后为空，则不算"当日无热榜"（应由上层提示"未找到符合条件的数据"），
    # 否则会误报成"今日暂无热榜"。
    if date and not hotspots and not (platform or keyword):
        result["empty"] = True
        result["message"] = f"指定日期 {date} 暂无热榜数据"

    return result


async def get_article_detail_handler(article_id: str) -> Dict[str, Any]:
    """
    获取文章详情处理器

    Args:
        article_id: 文章规范化 URL（url_norm）

    Returns:
        文章详情字典
    """
    from app.integrations import TrendRadarReader
    from hot_content_bridge.config import BridgeConfig

    # 从 article_id 中可能提取日期（格式可能为 "YYYY-MM-DD:url_norm"）
    date = None
    url_norm = article_id
    if ":" in article_id and article_id.startswith("20"):
        parts = article_id.split(":", 1)
        if len(parts) == 2:
            date = parts[0]
            url_norm = parts[1]

    cfg = BridgeConfig.load()
    reader = TrendRadarReader(cfg)
    article = reader.get_article_content(url_norm, date)

    if not article:
        raise ValueError(f"文章 '{article_id}' 未找到")

    # 兼容不同的数据库字段命名
    title = article.get("title") or article.get("title_snapshot") or article.get("extracted_title") or "未知标题"
    content = article.get("markdown") or article.get("content") or article.get("summary") or ""

    return {
        "id": article.get("id") or article.get("news_item_id") or article_id,
        "title": title,
        "content": content,
        "author": article.get("author") or article.get("source_author") or "",
        "source": article.get("platform_name") or article.get("platform_id") or "",
        "publish_time": article.get("publish_time") or article.get("fetched_at") or article.get("created_at") or "",
        "url": article.get("url") or article.get("url_norm") or "",
        "cover_image": article.get("cover_image") or "",
        "status": article.get("status") or "",
        "error": article.get("error") or "",
    }


async def get_trending_keywords_handler(
    date: Optional[str] = None,
    limit: int = 20,
) -> Dict[str, Any]:
    """
    获取热门关键词处理器

    简化实现：从热榜标题中提取高频关键词作为热门趋势词。
    """
    from app.integrations import TrendRadarReader
    from hot_content_bridge.config import BridgeConfig
    from collections import Counter
    import re

    cfg = BridgeConfig.load()
    reader = TrendRadarReader(cfg)

    if date:
        _, hotspots = reader.get_hotspots_with_articles(date)
    else:
        hotspots, _ = reader.get_all_hotspots_with_articles()

    # 关键词抽取：原实现仅按标点切分标题，产出的是「SZ)」「HK)」「2026」这类
    # 代码残片与年份，不构成可用的热门话题词。改为：
    #   1) 切分粒度细化到中英文词块（中文按 2-4 字滑窗，英文按单词）；
    #   2) 过滤停用词、纯数字、单位量词与股票代码后缀；
    #   3) 仅统计出现在多个不同标题中的词，避免同一篇长标题内重复刷高频次。
    word_counts: Counter = Counter()
    for item in hotspots:
        title = item.get("title", "") or ""
        if not title:
            continue
        # 同一标题内同一词只计一次（文档频次口径），更能反映话题广度
        seen_in_title = set()
        for token in _extract_title_terms(title):
            if token not in seen_in_title:
                seen_in_title.add(token)
                word_counts[token] += 1

    # 仅保留在 >=2 个标题中出现的词；不足时放宽，保证有结果可返回
    multi_doc = [(w, c) for w, c in word_counts.most_common() if c >= 2]
    top_keywords = (multi_doc or word_counts.most_common())[:limit]
    keywords = [{"word": w, "count": c, "frequency": c} for w, c in top_keywords]

    return {
        "keywords": keywords,
        "total": len(keywords),
        "date": date or "latest",
        "source_items": len(hotspots),
    }


async def get_platform_stats_handler(
    date_range: Optional[str] = None,
) -> Dict[str, Any]:
    """
    获取平台统计处理器

    Args:
        date_range: 日期范围（"YYYY-MM-DD,YYYY-MM-DD"）

    Returns:
        统计数据
    """
    from app.integrations import TrendRadarReader
    from hot_content_bridge.config import BridgeConfig
    from collections import Counter

    cfg = BridgeConfig.load()
    reader = TrendRadarReader(cfg)

    # 获取所有热榜数据
    all_hotspots, date_dist_dict = reader.get_all_hotspots_with_articles()

    # 基础统计
    stats = {
        "total_items": len(all_hotspots),
        "total_dates": len(date_dist_dict) if isinstance(date_dist_dict, dict) else 0,
        "date_distribution": {},
        "platforms": {},
        "top_items": [],
    }

    # 日期分布（dict 可能是普通 dict）
    if isinstance(date_dist_dict, dict):
        # 按日期排序，取前 30 个
        sorted_dates = sorted(date_dist_dict.items(), key=lambda x: x[1], reverse=True)
        stats["date_distribution"] = dict(sorted_dates[:30])

    # 平台统计
    platform_counter: Counter = Counter()
    for item in all_hotspots:
        platform = item.get("platform_name") or item.get("platform_id", "unknown")
        platform_counter[platform] += 1

    stats["platforms"] = dict(platform_counter.most_common(20))

    # Top 热点（按排名聚合）
    top_items = sorted(all_hotspots, key=lambda x: x.get("rank", 999))[:10]
    stats["top_items"] = [
        {
            "title": item.get("title"),
            "platform": item.get("platform_name") or item.get("platform_id"),
            "rank": item.get("rank"),
        }
        for item in top_items
    ]

    return stats


def _calculate_trend(rank_history: list) -> str:
    """计算趋势"""
    if not rank_history or len(rank_history) < 2:
        return "new"

    try:
        # rank_history 可能是 list of dict 或 list of int
        if isinstance(rank_history[0], dict):
            latest_rank = rank_history[0].get("rank", 0)
            prev_rank = rank_history[1].get("rank", 0)
        else:
            latest_rank = rank_history[0]
            prev_rank = rank_history[1]

        if latest_rank < prev_rank:
            return "up"
        elif latest_rank > prev_rank:
            return "down"
        else:
            return "same"
    except Exception:
        return "new"


# 在模块加载完成后自动注册内置工具
# 确保 register_builtin_tools() 和所有 handler 函数都已定义后再调用
try:
    if registry and not getattr(registry, "_initialized", False):
        register_builtin_tools()
        registry._initialized = True
        logger.info("已自动注册内置工具集")
except Exception as e:
    logger.warning(f"自动注册内置工具失败: {e}")
