import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { X, Check } from "lucide-react";
import { api } from "../api";
import type { Preset } from "../types";

interface Props {
  onClose: () => void;
  onSubscribed: () => void;
}

export default function PresetModal({ onClose, onSubscribed }: Props) {
  const [presets, setPresets] = useState<Preset[]>([]);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  useEffect(() => {
    api
      .presets()
      .then((r) => setPresets(r.presets))
      .finally(() => setLoading(false));
  }, []);

  const toggle = (url: string) =>
    setChecked((s) => {
      const n = new Set(s);
      n.has(url) ? n.delete(url) : n.add(url);
      return n;
    });

  const all = checked.size === presets.length;
  const toggleAll = () =>
    setChecked(all ? new Set() : new Set(presets.map((p) => p.url)));

  async function subscribe() {
    const picks = presets.filter((p) => checked.has(p.url));
    if (!picks.length) return;
    setBusy(true);
    setMsg(null);
    try {
      const res = await api.bulkSubscribe(
        picks.map((p) => ({
          name: p.name,
          url: p.url,
          source_type: p.source_type,
          max_age_days: p.max_age_days,
          crawl_interval_seconds: p.crawl_interval_seconds,
        }))
      );
      setMsg(`已订阅 ${res.created_count} 个，跳过已存在 ${res.skipped_count} 个`);
      onSubscribed();
      setTimeout(onClose, 900);
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <motion.div
      className="fixed inset-0 z-40 flex items-center justify-center p-4"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
    >
      <div className="absolute inset-0 bg-black/50" onClick={onClose} />
      <motion.div
        className="glass relative w-full max-w-lg rounded-2xl p-6"
        initial={{ scale: 0.94, y: 10 }}
        animate={{ scale: 1, y: 0 }}
      >
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-semibold">批量订阅常见 RSS 源</h2>
          <button className="btn btn-ghost" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <label className="flex items-center gap-2 mb-3 cursor-pointer text-sm text-ink-600">
          <input type="checkbox" checked={all} onChange={toggleAll} className="accent-primary" />
          全选（共 {presets.length} 个）
        </label>

        <div className="max-h-72 overflow-y-auto space-y-2">
          {loading && <p className="text-ink-600 text-sm">加载预设清单…</p>}
          {presets.map((p) => (
            <label
              key={p.url}
              className="flex items-start gap-3 p-3 rounded-xl bg-[#FCEEEC] hover:bg-[#F6DCD8] cursor-pointer"
            >
              <input
                type="checkbox"
                checked={checked.has(p.url)}
                onChange={() => toggle(p.url)}
                className="accent-primary mt-1"
              />
              <div className="min-w-0">
                <div className="text-sm font-medium text-ink-900">{p.name}</div>
                <div className="text-xs text-ink-600 truncate">{p.url}</div>
              </div>
            </label>
          ))}
        </div>

        {msg && <p className="text-sm text-primary-dark mt-3">{msg}</p>}

        <div className="flex gap-3 mt-4">
          <button
            className="btn btn-primary flex-1"
            onClick={subscribe}
            disabled={busy || !checked.size}
          >
            <Check size={16} /> 订阅选中（{checked.size}）
          </button>
          <button className="btn btn-ghost" onClick={onClose}>
            取消
          </button>
        </div>
      </motion.div>
    </motion.div>
  );
}
