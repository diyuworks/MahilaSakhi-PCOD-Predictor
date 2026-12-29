#!/usr/bin/env python3
"""Measure REAL RSS memory (MB) and cold/warm latency (ms) for TF-IDF vs FAISS vector.

Runs each retriever in a clean isolated subprocess so memory measurements do
not pollute each other. Compares measured RSS against Render free tier (512 MB).

Usage:
  python scripts/bench_retriever_resources.py
"""
import json
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BACKEND = os.path.join(ROOT, "backend")

SNIPPET = r"""
import json, os, sys, time, psutil
sys.path.insert(0, {backend!r})
proc = psutil.Process(os.getpid())
rss_start_mb = proc.memory_info().rss / (1024 * 1024)

mode = {mode!r}
os.environ["HF_HUB_OFFLINE"] = "1"
from v3.knowledge import load_chunks, rank_chunks
chunks = load_chunks(only_verified=False)
rss_after_import_mb = proc.memory_info().rss / (1024 * 1024)

t0 = time.perf_counter()
_ = rank_chunks("hirsutism rapid androgen worsening", chunks, k=3, retriever=mode)
cold_ms = (time.perf_counter() - t0) * 1000
rss_after_cold_mb = proc.memory_info().rss / (1024 * 1024)

queries = [
    "What are the revised 2003 Rotterdam criteria?",
    "My chin hair suddenly got thicker, could it be a tumor?",
    "PHQ-9 mood score item 9 self harm safety",
    "snoring loudly daytime sleepiness lean PCOS",
    "folic acid ovulation induction pregnancy planning",
]
times = []
for q in queries:
    t1 = time.perf_counter()
    _ = rank_chunks(q, chunks, k=3, retriever=mode)
    times.append((time.perf_counter() - t1) * 1000)

rss_after_warm_mb = proc.memory_info().rss / (1024 * 1024)
print(json.dumps({{
    "mode": mode,
    "rss_start_mb": round(rss_start_mb, 1),
    "rss_after_import_mb": round(rss_after_import_mb, 1),
    "rss_after_cold_mb": round(rss_after_cold_mb, 1),
    "rss_after_warm_mb": round(rss_after_warm_mb, 1),
    "cold_latency_ms": round(cold_ms, 2),
    "warm_avg_ms": round(sum(times) / len(times), 2),
    "warm_max_ms": round(max(times), 2),
    "warm_min_ms": round(min(times), 2),
}}))
"""


def main():
    print("=" * 78)
    print("  Retriever Resource Benchmark (isolated subprocesses, psutil RSS)")
    print("  Deploy host reference (docs/DEPLOY.md): Render free tier = 512 MB RAM")
    print("=" * 78)
    for mode in ("tfidf", "vector"):
        code = SNIPPET.format(backend=BACKEND, mode=mode)
        out = subprocess.check_output([sys.executable, "-c", code], text=True)
        # Parse last JSON line (transformers may emit progress output)
        data = json.loads([l for l in out.splitlines() if l.strip().startswith("{")][-1])
        fits_512 = "YES" if data["rss_after_warm_mb"] < 512 else "NO (exceeds 512 MB)"
        print(f"\n[{mode.upper()}]")
        print(f"  RSS start / after import / cold / warm (MB): "
              f"{data['rss_start_mb']} / {data['rss_after_import_mb']} / "
              f"{data['rss_after_cold_mb']} / {data['rss_after_warm_mb']}")
        print(f"  Cold query latency (ms) : {data['cold_latency_ms']}")
        print(f"  Warm query latency (ms) : avg={data['warm_avg_ms']} "
              f"(min={data['warm_min_ms']}, max={data['warm_max_ms']})")
        print(f"  Fits Render 512 MB RAM? : {fits_512}")


if __name__ == "__main__":
    main()
