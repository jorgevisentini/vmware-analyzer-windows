"""Utilitarios: conversao segura de valores, cronometro, threads e progresso."""

import os
from time import perf_counter

from .log import debug_print


def safe_get_value(value, default_type='string'):
    if value is None or value == "":
        return 0
    try:
        if default_type == 'number':
            if isinstance(value, (int, float)):
                return value
            if isinstance(value, str):
                v = value.strip().replace(',', '.')
                try:
                    return float(v) if '.' in v else int(v)
                except Exception:
                    return 0
            return 0
        s = str(value).strip()
        return s if s else 0
    except Exception:
        return 0


class PerfTimer:
    def __init__(self):
        self._start = perf_counter()
        self._marks = []
        self._last = self._start

    def mark(self, label):
        now = perf_counter()
        self._marks.append({
            'label': str(label),
            'since_last_s': now - self._last,
            'since_start_s': now - self._start
        })
        self._last = now

    def summary_text(self):
        lines = []
        lines.append("\n===== PERF SUMMARY (seconds) =====")
        for m in self._marks:
            lines.append(f" - {m['label']}: +{m['since_last_s']:.3f}s (total {m['since_start_s']:.3f}s)")
        total = perf_counter() - self._start
        lines.append(f" - TOTAL: {total:.3f}s")
        lines.append("==================================\n")
        return "\n".join(lines)


def _calc_workers(item_count, default_max_workers, env_var_name):
    try:
        raw = os.getenv(env_var_name, "").strip()
        if raw != "":
            v = int(raw)
            if v < 1:
                return 1
            return min(v, max(1, item_count))
    except Exception:
        pass
    if item_count <= 0:
        return 1
    return max(1, min(default_max_workers, item_count))


def _progress_step(label, done, total, start_ts, state, min_interval=0.5):
    """Progresso (nivel 1): marcos a cada ~10% (+ item final), com anti-rajada e ETA estimado."""
    try:
        total = int(total)
    except Exception:
        total = 0
    if total <= 0:
        return
    step = max(1, total // 10)
    is_last = done >= total
    if not (is_last or done % step == 0):
        return
    now = perf_counter()
    if not is_last and (now - state.get('last', 0.0)) < min_interval:
        return
    state['last'] = now
    pct = int(done * 100 / total)
    elapsed = now - start_ts
    eta = (elapsed / done) * (total - done) if done > 0 else 0
    debug_print(f"   {label}: {done}/{total} ({pct}%) - ~{int(eta)}s restantes", 1)
