"""Retrieval Evaluation Harness: compares FTS5 vs Qdrant Dense vs Hybrid RRF on RU & EN queries."""

from __future__ import annotations

import json
import math
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.doctor import _read_meminfo_gib
from poe2_workbench.search.hybrid import HybridSearcher


@dataclass
class ModeEvalMetrics:
    mode: str
    slice_name: str
    n_queries: int
    recall_at_5: float
    recall_at_15: float
    mrr_at_10: float
    ndcg_at_10: float
    p50_ms: float
    p95_ms: float


def _dcg(relevances: list[int]) -> float:
    return sum(rel / math.log2(idx + 2) for idx, rel in enumerate(relevances))


def _evaluate_query_hits(returned_ids: list[str], expected: set[str]) -> tuple[float, float, float, float]:
    if not expected:
        return 0.0, 0.0, 0.0, 0.0
    top5 = returned_ids[:5]
    top10 = returned_ids[:10]
    top15 = returned_ids[:15]

    r5 = len(set(top5) & expected) / len(expected)
    r15 = len(set(top15) & expected) / len(expected)

    mrr10 = 0.0
    for idx, eid in enumerate(top10, start=1):
        if eid in expected:
            mrr10 = 1.0 / idx
            break

    rels = [1 if eid in expected else 0 for eid in top10]
    ideal_rels = [1] * min(len(expected), 10)
    idcg = _dcg(ideal_rels)
    ndcg10 = (_dcg(rels) / idcg) if idcg > 0 else 0.0
    return r5, r15, mrr10, ndcg10


def run_retrieval_eval(
    golden_path: Path = Path("evals/golden_queries.yaml"),
    modes: tuple[str, ...] = ("exact", "semantic", "hybrid"),
    settings: Settings | None = None,
    out_report_path: Path | None = Path("data/eval_report.json"),
) -> dict[str, Any]:
    """Run retrieval eval across search modes and return structured metrics + misses."""
    cfg = settings or get_settings()
    raw = yaml.safe_load(golden_path.read_text(encoding="utf-8")) or {}
    queries = raw.get("queries") or []

    results: list[dict[str, Any]] = []
    misses_by_mode: dict[str, list[dict[str, Any]]] = {}

    with HybridSearcher(cfg) as searcher:
        for mode in modes:
            per_lang: dict[str, list[tuple[float, float, float, float, float]]] = {
                "all": [],
                "ru": [],
                "en": [],
            }
            misses: list[dict[str, Any]] = []

            for q in queries:
                expected = set(q.get("expected_ids") or [])
                hits, meta = searcher.search(
                    q["query"],
                    mode=mode,
                    entity_types=q.get("entity_types"),
                    limit=15,
                )
                returned_ids = [h.id for h in hits]
                r5, r15, mrr10, ndcg10 = _evaluate_query_hits(returned_ids, expected)
                ms = float(meta.get("elapsed_ms", 0.0))

                entry = (r5, r15, mrr10, ndcg10, ms)
                per_lang["all"].append(entry)
                lang = str(q.get("lang", "en"))
                if lang in per_lang:
                    per_lang[lang].append(entry)

                if r5 < 1.0:
                    misses.append(
                        {
                            "id": q["id"],
                            "lang": lang,
                            "query": q["query"],
                            "expected": sorted(expected),
                            "got_top5": returned_ids[:5],
                            "recall_at_15": round(r15, 3),
                        }
                    )

            misses_by_mode[mode] = misses
            for slice_name in ("all", "ru", "en"):
                rows = per_lang[slice_name]
                if not rows:
                    continue
                latencies = sorted(r[4] for r in rows)
                p50 = statistics.median(latencies)
                p95_idx = min(int(math.ceil(0.95 * len(latencies))) - 1, len(latencies) - 1)
                p95 = latencies[max(p95_idx, 0)]
                results.append(
                    {
                        "mode": mode,
                        "slice": slice_name,
                        "n": len(rows),
                        "recall_at_5": round(sum(r[0] for r in rows) / len(rows), 4),
                        "recall_at_15": round(sum(r[1] for r in rows) / len(rows), 4),
                        "mrr_at_10": round(sum(r[2] for r in rows) / len(rows), 4),
                        "ndcg_at_10": round(sum(r[3] for r in rows) / len(rows), 4),
                        "p50_ms": round(p50, 2),
                        "p95_ms": round(p95, 2),
                    }
                )

    tot_ram, avail_ram, ram_pct = _read_meminfo_gib()
    payload = {
        "model": cfg.embedding_model,
        "collection": cfg.qdrant_collection,
        "wsl_ram": {
            "total_gib": round(tot_ram, 2),
            "avail_gib": round(avail_ram, 2),
            "used_pct": round(ram_pct, 1),
        },
        "metrics": results,
        "misses_in_top5": misses_by_mode,
    }
    if out_report_path:
        out_report_path.parent.mkdir(parents=True, exist_ok=True)
        out_report_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload


if __name__ == "__main__":
    from rich.console import Console
    from rich.table import Table

    console = Console()
    report = run_retrieval_eval()
    t = Table(title=f"Retrieval Eval — {report['model']} (WSL2 RAM: {report['wsl_ram']['used_pct']}%)")
    t.add_column("Mode", style="bold")
    t.add_column("Slice")
    t.add_column("N", justify="right")
    t.add_column("Recall@5", justify="right")
    t.add_column("Recall@15", justify="right")
    t.add_column("MRR@10", justify="right")
    t.add_column("NDCG@10", justify="right")
    t.add_column("p50 ms", justify="right")
    t.add_column("p95 ms", justify="right")
    for m in report["metrics"]:
        t.add_row(
            m["mode"],
            m["slice"],
            str(m["n"]),
            f"{m['recall_at_5']:.3f}",
            f"{m['recall_at_15']:.3f}",
            f"{m['mrr_at_10']:.3f}",
            f"{m['ndcg_at_10']:.3f}",
            f"{m['p50_ms']:.1f}",
            f"{m['p95_ms']:.1f}",
        )
    console.print(t)
