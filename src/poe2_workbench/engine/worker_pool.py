"""Parallel pool of persistent headless PoB2 LuaJIT JSON-RPC workers via Docker Compose."""

from __future__ import annotations

import atexit
import json
import queue
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from poe2_workbench.config import Settings, get_settings


class LuaRpcError(RuntimeError):
    """Raised when the headless LuaJIT worker returns an RPC error or crashes."""


class LuaRpcWorker:
    """Single long-lived headless PoB2 LuaJIT container communicating via NDJSON stdio."""

    def __init__(self, worker_id: int, project_dir: Path) -> None:
        self.worker_id = worker_id
        self.project_dir = project_dir
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._req_id = 0

    def _start(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        cmd = [
            "docker",
            "compose",
            "--profile",
            "engine",
            "run",
            "-T",
            "--rm",
            "pob2-worker",
            "luajit",
            "/bridge/rpc_worker.lua",
        ]
        self._proc = subprocess.Popen(
            cmd,
            cwd=str(self.project_dir),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )

    def close(self) -> None:
        with self._lock:
            if self._proc is not None:
                try:
                    if self._proc.stdin:
                        self._proc.stdin.close()
                    self._proc.terminate()
                    self._proc.wait(timeout=3)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
                finally:
                    self._proc = None

    def call(self, method: str, params: dict[str, Any] | None = None, retry: bool = True) -> Any:
        """Send one JSON-RPC request and return the `result` payload."""
        with self._lock:
            self._start()
            assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
            self._req_id += 1
            rid = self._req_id
            req_line = json.dumps(
                {"id": rid, "method": method, "params": params or {}},
                ensure_ascii=False,
                separators=(",", ":"),
            )
            try:
                self._proc.stdin.write(req_line + "\n")
                self._proc.stdin.flush()
                while True:
                    line = self._proc.stdout.readline()
                    if not line:
                        raise LuaRpcError(f"Worker {self.worker_id} closed stdout unexpectedly")
                    line = line.strip()
                    if not line.startswith("{"):
                        continue
                    resp = json.loads(line)
                    if resp.get("id") != rid:
                        continue
                    if resp.get("error"):
                        raise LuaRpcError(str(resp["error"]))
                    return resp.get("result")
            except (BrokenPipeError, OSError, LuaRpcError) as exc:
                if isinstance(exc, LuaRpcError) and "closed stdout" not in str(exc):
                    raise
                self._proc = None
                if retry:
                    self._start()
                    return self._call_unlocked_retry(method, params or {})
                raise

    def _call_unlocked_retry(self, method: str, params: dict[str, Any]) -> Any:
        assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
        self._req_id += 1
        rid = self._req_id
        self._proc.stdin.write(
            json.dumps({"id": rid, "method": method, "params": params}, ensure_ascii=False) + "\n"
        )
        self._proc.stdin.flush()
        while True:
            line = self._proc.stdout.readline()
            if not line:
                raise LuaRpcError(f"Worker {self.worker_id} crashed on retry")
            line = line.strip()
            if not line.startswith("{"):
                continue
            resp = json.loads(line)
            if resp.get("id") == rid:
                if resp.get("error"):
                    raise LuaRpcError(str(resp["error"]))
                return resp.get("result")


class PoB2WorkerPool:
    """Thread-safe pool of warm LuaJIT workers supporting parallel candidate sweeps."""

    def __init__(
        self,
        pool_size: int | None = None,
        settings: Settings | None = None,
        project_dir: Path | None = None,
    ) -> None:
        cfg = settings or get_settings()
        self.pool_size = max(1, pool_size or cfg.pob2_pool_size)
        self.project_dir = project_dir or Path.cwd()
        self._workers: list[LuaRpcWorker] = [LuaRpcWorker(i, self.project_dir) for i in range(self.pool_size)]
        self._idle: queue.Queue[LuaRpcWorker] = queue.Queue()
        for w in self._workers:
            self._idle.put(w)
        atexit.register(self.close)

    def close(self) -> None:
        for w in self._workers:
            w.close()

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        worker = self._idle.get()
        try:
            return worker.call(method, params)
        finally:
            self._idle.put(worker)

    def parallel_sweep(
        self,
        base_xml: str,
        category: str,
        candidates: list[Any],
    ) -> dict[str, Any]:
        """Shard candidates across all workers in parallel and merge results."""
        t0 = time.perf_counter()
        if not candidates:
            return {"baseline": {}, "results": [], "elapsed_seconds": 0.0, "workers_used": 0}

        n_shards = min(self.pool_size, len(candidates))
        if n_shards == 1:
            res = self.call(
                "sweep_candidates",
                {"base_xml": base_xml, "category": category, "candidates": candidates},
            )
            res["elapsed_seconds"] = round(time.perf_counter() - t0, 2)
            res["workers_used"] = 1
            return res

        shards: list[list[Any]] = [[] for _ in range(n_shards)]
        for idx, cand in enumerate(candidates):
            shards[idx % n_shards].append(cand)

        def run_shard(shard_cands: list[Any]) -> dict[str, Any]:
            return self.call(
                "sweep_candidates",
                {"base_xml": base_xml, "category": category, "candidates": shard_cands},
            )

        merged_results: list[dict[str, Any]] = []
        baseline: dict[str, Any] = {}
        with ThreadPoolExecutor(max_workers=n_shards) as ex:
            futures = [ex.submit(run_shard, sh) for sh in shards if sh]
            for fut in futures:
                part = fut.result()
                if not baseline and part.get("baseline"):
                    baseline = part["baseline"]
                merged_results.extend(part.get("results") or [])

        return {
            "baseline": baseline,
            "results": merged_results,
            "elapsed_seconds": round(time.perf_counter() - t0, 2),
            "workers_used": n_shards,
        }
