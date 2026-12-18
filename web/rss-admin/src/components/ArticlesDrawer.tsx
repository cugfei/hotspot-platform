import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { X, ExternalLink, ChevronDown, ChevronRight } from "lucide-react";
import { api } from "../api";
import type { RssArticle } from "../types";

interface Props {
  feedId: string;
  feedName: string;
  onClose: () => void;
}

export default function ArticlesDrawer({ feedId, feedName, onClose }: Props) {
  const [items, setItems] = useState<RssArticle[]>([]);
  const [loading, setLoading] = useState(true);
  const [openId, setOpenId] = useState<number | null>(null);

  useEffect(() => {
    api
      .articles(feedId)
      .then((r) => setItems(r.articles))
      .finally(() => setLoading(false));
  }, [feedId]);

  const dot = (s: RssArticle["crawl_status"]) =>
    s === "success" ? "bg-ok" : s === "failed" ? "bg-err" : "bg-warn";

  return (
    <motion.div
      className="fixed inset-0 z-40 flex justify-end"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
    >
      <div className="absolute inset-0 bg-black/50" onClick={onClose} />
      <motion.aside
        className="glass relative w-full max-w-md h-full overflow-y-auto p-6"
        initial={{ x: "100%" }}
        animate={{ x: 0 }}
        exit={{ x: "100%" }}
        transition={{ type: "tween", duration: 0.28 }}
      >
        <div className="flex items-center justify-between mb-4">
          <div>
            <h2 className="text-lg font-semibold">最近文章</h2>
            <p className="text-xs text-ink-600">{feedName}</p>
          </div>
          <button className="btn btn-ghost" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        {loading && <p className="text-ink-600 text-sm">加载中…</p>}
        {!loading && !items.length && (
          <p className="text-ink-600 text-sm">暂无文章（等待下一轮同步抓取）。</p>
        )}

        <div className="space-y-3">
          {items.map((a) => {
            const open = openId === a.id;
            return (
              <div
                key={a.id}
                className="p-3 rounded-xl bg-[#FCEEEC] hover:bg-[#F6DCD8] transition"
              >
                <button
                  className="w-full text-left flex items-start gap-2"
                  onClick={() => setOpenId(open ? null : a.id)}
                >
                  <span className={`mt-1.5 w-2 h-2 rounded-full shrink-0 ${dot(a.crawl_status)}`} />
                  {open ? (
                    <ChevronDown size={14} className="mt-1 text-ink-600 shrink-0" />
                  ) : (
                    <ChevronRight size={14} className="mt-1 text-ink-600 shrink-0" />
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="text-sm font-medium text-ink-900">{a.title}</div>
                    <div className="text-xs text-ink-600 mt-0.5">
                      状态：{a.crawl_status}
                      {a.publish_time ? ` · ${a.publish_time.slice(0, 10)}` : ""}
                      {a.author ? ` · ${a.author}` : ""}
                      {a.has_content ? " · 已爬正文" : ""}
                    </div>
                  </div>
                </button>

                {open && (
                  <div className="mt-3 pl-4 space-y-3">
                    {a.crawl_status === "failed" && a.crawl_error && (
                      <p className="text-xs text-err bg-err/10 rounded p-2">
                        爬取失败：{a.crawl_error}
                      </p>
                    )}
                    {a.summary && (
                      <div>
                        <div className="text-xs text-ink-600 mb-1">摘要</div>
                        <p className="text-sm text-ink-700 whitespace-pre-wrap break-words">
                          {a.summary}
                        </p>
                      </div>
                    )}
                    {a.content ? (
                      <div>
                        <div className="text-xs text-ink-600 mb-1">正文（crawl4ai 抓取）</div>
                        <div className="text-sm text-ink-800 whitespace-pre-wrap break-words max-h-80 overflow-y-auto bg-[#F2EDE4] rounded p-3">
                          {a.content}
                        </div>
                      </div>
                    ) : (
                      <p className="text-xs text-ink-600">暂无正文（未爬取或爬取失败）。</p>
                    )}
                    {a.url && (
                      <a
                        href={a.url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-xs text-primary hover:underline"
                      >
                        查看原文 <ExternalLink size={12} />
                      </a>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </motion.aside>
    </motion.div>
  );
}
