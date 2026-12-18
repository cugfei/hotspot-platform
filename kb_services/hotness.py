# coding=utf-8
"""热榜综合热度分计算（kb_services 侧，与 trendRadar 保持一致）。

⚠️ 同步自 trendRadar/trendradar/core/analyzer.py::calculate_news_weight
（默认权重同步自 trendradar/core/loader.py::_load_weight_config）。
改公式或权重时必须同步以下位置，否则「热榜排序 / 知识库热度 / 报告推送」会不一致：
  - trendRadar/trendradar/core/analyzer.py
  - app/integrations/hotness.py
  - kb_services/hotness.py   （本文件，入库知识库时的热度分）

公式（综合热度分，0~100 量级，天然跨平台可比，不依赖 platform_id）：
    rank_weight      = 平均(11 - min(rank, 10)) × 10      # 排名越靠前分越高
    frequency_weight = min(count, 10) × 10                # 出现轮次越多越热
    hotness_weight   = (高排名次数 / 总出现次数) × 100     # 高排名占比
    total = rank_weight×RANK_WEIGHT + frequency_weight×FREQUENCY_WEIGHT + hotness_weight×HOTNESS_WEIGHT
"""
from typing import Dict, List, Optional

DEFAULT_WEIGHT_CONFIG: Dict[str, float] = {
    "RANK_WEIGHT": 0.6,
    "FREQUENCY_WEIGHT": 0.3,
    "HOTNESS_WEIGHT": 0.1,
}

DEFAULT_RANK_THRESHOLD = 10


def calculate_news_weight(
    title_data: Dict,
    rank_threshold: int = DEFAULT_RANK_THRESHOLD,
    weight_config: Optional[Dict] = None,
) -> float:
    if weight_config is None:
        weight_config = DEFAULT_WEIGHT_CONFIG

    ranks = [r for r in (title_data.get("ranks") or []) if r is not None]
    if not ranks:
        return 0.0

    count = title_data.get("count") or len(ranks)

    rank_score_sum = 0
    high_rank_count = 0
    for rank in ranks:
        try:
            r = int(rank)
        except (TypeError, ValueError):
            continue
        rank_score_sum += 11 - min(r, 10)
        if r <= rank_threshold:
            high_rank_count += 1

    if not ranks:
        return 0.0

    rank_weight = (rank_score_sum / len(ranks)) * 10
    frequency_weight = min(count, 10) * 10
    hotness_weight = (high_rank_count / len(ranks)) * 100

    total = (
        rank_weight * weight_config["RANK_WEIGHT"]
        + frequency_weight * weight_config["FREQUENCY_WEIGHT"]
        + hotness_weight * weight_config["HOTNESS_WEIGHT"]
    )
    return round(total, 2)
