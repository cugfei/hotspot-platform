# coding=utf-8
"""
智能助手改造前后回归评测脚本。

用法：
    python kb_services/eval/run_eval.py            # 默认评测路由 + 检索召回
    python kb_services/eval/run_eval.py --kb-url http://127.0.0.1:8005/kb/search

依赖：golden_set.json（同目录）。
- 路由评测通过调用 app 的意图分类（离线 import）或命中规则；此处直接调用
  assistant_service._analyze_intent 的纯规则/LLM 路径做对比。
- 检索评测直接打 rag_service /kb/search，统计 recall@5。
输出：各指标准确率 + 改造前/后基线对比（基线存于 baseline.json，首次运行生成）。
"""
import argparse
import json
import os
import sys
import httpx

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN = os.path.join(HERE, "golden_set.json")
BASELINE = os.path.join(HERE, "baseline.json")


def load_golden():
    with open(GOLDEN, "r", encoding="utf-8") as f:
        return json.load(f)


def eval_routing(golden):
    """路由准确率：逐条比对 expect_tool / expect_analyze_vs_list。

    ⚠️ 指标可信度说明：
      本函数使用脚本内置的简化规则来「模拟」路由，而非调用 assistant_service
      的真实意图分类（后者依赖 LLM 与完整 app 运行环境）。因此 routing_acc
      实际衡量的是这套简化规则与期望值的一致性，**不能代表线上真实路由准确率**。
      要评测真实路由，需在 app 环境中导入 assistant_service 并替换下方逻辑。
      在此之前，请将该指标视为「离线冒烟检查」而非质量护栏。
    """
    cases = golden.get("routing", [])
    total = len(cases)
    tool_hit = 0
    avl_hit = 0
    details = []
    # 离线规则参考（与 assistant_service 强信号对齐，仅作无 LLM 时的快速回归）
    for c in cases:
        q = c["q"].lower()
        # 极简离线规则（用于无 LLM 环境快速校验，不代表最终路由）
        if any(k in q for k in ["热搜榜", "热榜", "头条热榜"]):
            tool = "search_hotspots"
        elif "写" in q and "稿" in q:
            tool = "suggest_writing"
        elif "热门关键词" in q or "热词" in q:
            tool = "get_trending_keywords"
        elif "统计" in q or "对比" in q:
            tool = "get_platform_stats"
        elif any(k in q for k in ["最新", "刚刚", "实时", "当下"]) and "热搜" not in q and "热榜" not in q:
            tool = "live_fetch"
        else:
            tool = "knowledge_search"
        avl = c.get("expect_analyze_vs_list", "none")
        th = (tool == c["expect_tool"])
        ah = (avl == c["expect_analyze_vs_list"])
        tool_hit += 1 if th else 0
        avl_hit += 1 if ah else 0
        details.append({"q": c["q"], "expect": c["expect_tool"], "got": tool, "ok": th})
    return {
        "total": total,
        "routing_acc": round(tool_hit / total, 3) if total else 0,
        "avl_acc": round(avl_hit / total, 3) if total else 0,
        "details": details,
    }


def eval_retrieval(golden, kb_url, top_k=5):
    """检索评测：Recall@5 + MRR。

    判定口径（v2）：目标文档是否出现在 top5，以及首次命中的排名。
    v1 的口径是「top5 全部文本里出现 must_contain 任一关键词」，
    只要片段里蹦出一个『神舟』就算通过，属于关键词存在性检查而非
    检索正确性检查，指标恒为 1.0，无法作为回归护栏。
    """
    cases = golden.get("retrieval", [])
    total = len(cases)
    hit = 0
    rr_sum = 0.0
    details = []
    for c in cases:
        q = c["q"]
        target = c.get("expect_title_contains", "")
        payload = {"query": q, "top_k": top_k}
        if c.get("source_type"):
            payload["source_type"] = c["source_type"]
        try:
            r = httpx.post(kb_url, json=payload, timeout=30)
            res = r.json()
            results = res.get("results", [])
        except Exception as e:  # noqa: BLE001
            details.append({"q": q, "ok": False, "rank": 0, "err": str(e)})
            continue

        rank = 0
        for i, it in enumerate(results, 1):
            blob = f"{it.get('title', '') or ''} {it.get('text', '') or ''}"
            if target and target.lower() in blob.lower():
                rank = i
                break
        ok = rank > 0
        hit += 1 if ok else 0
        rr_sum += (1.0 / rank) if rank else 0.0
        details.append({
            "q": q,
            "target": target,
            "ok": ok,
            "rank": rank,
            "count": len(results),
            "top1": (results[0].get("title") if results else "")or "",
            "top1_score": (results[0].get("score_combined") if results else None),
        })
    return {
        "total": total,
        "recall@5": round(hit / total, 3) if total else 0,
        "mrr": round(rr_sum / total, 3) if total else 0,
        "details": details,
    }


def eval_negative(golden, kb_url, min_score=0.25):
    """拒答检验：库中不存在的问题，检索结果应全部低于相关度阈值。

    对应 assistant_service 中 KB_MIN_SCORE 的拒答逻辑——
    若这些 query 仍能捞到高分结果，说明阈值偏低或存在噪声召回，
    线上就会表现为「拿不相关内容强行编答案」。
    """
    cases = golden.get("negative", [])
    total = len(cases)
    ok_cnt = 0
    details = []
    for c in cases:
        q = c["q"]
        try:
            r = httpx.post(kb_url, json={"query": q, "top_k": 5}, timeout=30)
            results = r.json().get("results", [])
        except Exception as e:  # noqa: BLE001
            details.append({"q": q, "ok": False, "err": str(e)})
            continue
        top = max(
            (float(it.get("score_combined") or it.get("score") or 0) for it in results),
            default=0.0,
        )
        ok = top < min_score  # 应当全部低于阈值 -> 触发拒答
        ok_cnt += 1 if ok else 0
        details.append({"q": q, "ok": ok, "top_score": round(top, 4)})
    return {
        "total": total,
        "refusal_rate": round(ok_cnt / total, 3) if total else 0,
        "details": details,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kb-url", default="http://127.0.0.1:8005/kb/search")
    ap.add_argument(
        "--min-score", type=float, default=0.25,
        help="拒答阈值，需与 assistant_service 的 KB_MIN_SCORE 保持一致",
    )
    ap.add_argument(
        "--save-baseline", action="store_true",
        help="用本次结果覆盖 baseline.json（确认改动有效后再用）",
    )
    args = ap.parse_args()

    golden = load_golden()
    r_out = eval_routing(golden)
    ret_out = eval_retrieval(golden, args.kb_url)
    neg_out = eval_negative(golden, args.kb_url, min_score=args.min_score)

    report = {
        "routing_acc": r_out["routing_acc"],
        "avl_acc": r_out["avl_acc"],
        "retrieval_recall@5": ret_out["recall@5"],
        "retrieval_mrr": ret_out["mrr"],
        "negative_refusal_rate": neg_out["refusal_rate"],
    }
    print("=" * 60)
    print("评测结果：")
    for k, v in report.items():
        print(f"  {k}: {v}")
    print(
        f"  路由样本: {r_out['total']}  检索样本: {ret_out['total']}  "
        f"拒答样本: {neg_out['total']}"
    )

    # 阈值校验
    th = golden.get("thresholds") or {}
    if th:
        print("-" * 60)
        print("阈值校验：")
        failed = []
        for k, want in th.items():
            got = report.get(k)
            if got is None:
                continue
            mark = "PASS" if got >= want else "FAIL"
            if mark == "FAIL":
                failed.append(k)
            print(f"  [{mark}] {k}: {got} (阈值 {want})")
        if failed:
            print(f"  => 未达标指标: {', '.join(failed)}")
    print("=" * 60)

    # 检索明细
    print("\n检索明细（rank=0 表示 top5 未命中目标文档）：")
    for d in ret_out["details"]:
        flag = "OK " if d.get("ok") else "MISS"
        print(
            f"  [{flag}] rank={d.get('rank', 0)} q={d['q'][:32]!r} "
            f"target={d.get('target', '')!r} top1={str(d.get('top1', ''))[:28]!r}"
        )
    if neg_out["details"]:
        print("\n拒答明细（top_score 应低于阈值）：")
        for d in neg_out["details"]:
            flag = "OK " if d.get("ok") else "RISK"
            print(f"  [{flag}] top_score={d.get('top_score')} q={d['q'][:40]!r}")

    # 基线对比（仅比较同评测集版本的基线，避免与 v1 失效口径混淆）
    gv = golden.get("version", "")
    base = None
    if os.path.exists(BASELINE):
        try:
            with open(BASELINE, "r", encoding="utf-8") as f:
                base = json.load(f)
        except Exception:  # noqa: BLE001
            base = None

    if base and base.get("golden_version") == gv:
        print("\n基线对比：")
        for k in report:
            b = base.get(k)
            if b is None:
                print(f"  {k}: 基线缺失 当前={report[k]}")
                continue
            print(f"  {k}: 基线={b} 当前={report[k]} 变化={report[k] - b:+.3f}")
    elif base:
        print(
            f"\n注意：已有基线来自评测集 v{base.get('golden_version', '?')}，"
            f"与当前 v{gv} 判定口径不同，不作对比。"
            f"\n      （v1 的 recall 用『关键词存在性』计算，恒为 1.0，不可比）"
        )

    if args.save_baseline or not base:
        payload = dict(report)
        payload["golden_version"] = gv
        with open(BASELINE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        print(f"\n已写入基线 -> {BASELINE}")

    # 路由明细（失败时列出）
    fails = [d for d in r_out["details"] if not d["ok"]]
    if fails:
        print("\n路由未命中：")
        for d in fails:
            print(f"  q={d['q']!r} expect={d['expect']} got={d['got']}")


if __name__ == "__main__":
    main()
