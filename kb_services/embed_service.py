# coding=utf-8
"""
嵌入服务 embed_service

本地轻量嵌入（fastembed + BAAI/bge-small-zh-v1.5，onnxruntime，无 torch）。
对外暴露 POST /embed，供 rag_service 与导入脚本调用。
"""
import os
import re
import hashlib
import sqlite3
import threading
import logging
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from fastembed import TextEmbedding
import uvicorn

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("embed_service")

MODEL = os.getenv("EMBED_MODEL", "BAAI/bge-small-zh-v1.5")
HOST = os.getenv("EMBED_HOST", "127.0.0.1")
PORT = int(os.getenv("EMBED_PORT", "8004"))
# 离线/内网场景：当 EMBED_MODEL_PATH 指向已就绪的模型目录时，跳过 HuggingFace
# 下载（fastembed 的 specific_model_path），直接加载该目录。用于无外网环境下从
# 本地镜像（如 ModelScope 已下载的 Qdrant/bge-small-zh-v1.5）启动嵌入服务。
EMBED_MODEL_PATH = os.getenv("EMBED_MODEL_PATH", "").strip() or None

# 向量缓存：相同文本(同模型/同task)的向量缓存到本地 SQLite，避免重复计算，
# 显著降低导入与检索的 embed API 成本。仅对可哈希的确定性文本生效。
_CACHE_DB = os.getenv("EMBED_CACHE_DB", os.path.join(os.path.dirname(__file__), "embed_cache.db"))
_cache_lock = threading.Lock()


def _cache_key(text: str, task: str | None) -> str:
    return hashlib.sha256(f"{MODEL}|{task or ''}|{text}".encode("utf-8")).hexdigest()


def _init_cache():
    try:
        con = sqlite3.connect(_CACHE_DB, timeout=10)
        con.execute(
            "CREATE TABLE IF NOT EXISTS embed_cache ("
            "k TEXT PRIMARY KEY, vec TEXT, ctime REAL)"
        )
        con.commit()
        con.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("嵌入缓存初始化失败(将降级为无缓存): %s", e)


def _cache_get(text: str, task: str | None) -> list[float] | None:
    try:
        k = _cache_key(text, task)
        con = sqlite3.connect(_CACHE_DB, timeout=10)
        row = con.execute("SELECT vec FROM embed_cache WHERE k=?", (k,)).fetchone()
        con.close()
        if row:
            import json as _json
            return _json.loads(row[0])
    except Exception:  # noqa: BLE001
        pass
    return None


def _cache_put(text: str, task: str | None, vec: list[float]) -> None:
    try:
        import json as _json
        k = _cache_key(text, task)
        con = sqlite3.connect(_CACHE_DB, timeout=10)
        con.execute(
            "INSERT OR REPLACE INTO embed_cache (k, vec, ctime) VALUES (?,?,?)",
            (k, _json.dumps(vec), __import__("time").time()),
        )
        con.commit()
        con.close()
    except Exception:  # noqa: BLE001
        pass


_init_cache()

logger.info("加载嵌入模型: %s ...", MODEL)
embedder = TextEmbedding(MODEL, specific_model_path=EMBED_MODEL_PATH)
logger.info("嵌入模型加载完成%s", f" (本地路径: {EMBED_MODEL_PATH})" if EMBED_MODEL_PATH else "")


class EmbedReq(BaseModel):
    texts: list[str]
    task: str | None = None          # fastembed 任务类型（如 retrieval_query / retrieval_passage）
    batch_size: int = 32


app = FastAPI(title="embed-service", version="1.0.0")


@app.post("/embed")
def embed(req: EmbedReq):
    if not req.texts:
        raise HTTPException(400, "texts 不能为空")
    try:
        # 命中缓存的先直接取；未命中的批量计算后回写缓存。
        import json as _json
        texts = list(req.texts)
        cached: dict[int, list[float]] = {}
        miss_idx: list[int] = []
        miss_texts: list[str] = []
        for i, t in enumerate(texts):
            v = _cache_get(t, req.task)
            if v is not None:
                cached[i] = v
            else:
                miss_idx.append(i)
                miss_texts.append(t)
        vectors: list[list[float] | None] = [None] * len(texts)
        for i, v in cached.items():
            vectors[i] = v
        if miss_texts:
            computed = list(embedder.embed(miss_texts, batch_size=req.batch_size, task=req.task))
            for off, v in enumerate(computed):
                i = miss_idx[off]
                vec = v.tolist()
                vectors[i] = vec
                _cache_put(texts[i], req.task, vec)
        hit = len(cached)
        if hit:
            logger.info("嵌入缓存命中 %d/%d", hit, len(texts))
        return {
            "model": MODEL,
            "count": len(vectors),
            "cache_hit": hit,
            "vectors": vectors,
        }
    except Exception as e:  # noqa: BLE001
        logger.exception("嵌入失败")
        raise HTTPException(500, f"嵌入失败: {e}")


@app.get("/health")
def health():
    return {"status": "ok", "model": MODEL}


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT)
