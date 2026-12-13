"""Environment & runtime health checks (`workbench doctor`)."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import httpx
from rich.console import Console
from rich.table import Table

from poe2_workbench.config import Settings, get_settings

console = Console()


def _run_cmd(args: list[str], timeout: float = 5.0) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        out = (proc.stdout or proc.stderr or "").strip().splitlines()
        first = out[0] if out else ""
        return proc.returncode == 0, first
    except FileNotFoundError:
        return False, "not found"
    except subprocess.TimeoutExpired:
        return False, "timeout"


def _read_meminfo_gib() -> tuple[float, float, float]:
    """Return (total_gib, available_gib, used_pct) from /proc/meminfo."""
    vals: dict[str, int] = {}
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        return 0.0, 0.0, 0.0
    for line in meminfo.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":"):
            vals[parts[0][:-1]] = int(parts[1])
    total_kb = vals.get("MemTotal", 0)
    avail_kb = vals.get("MemAvailable", 0)
    if total_kb <= 0:
        return 0.0, 0.0, 0.0
    total_gib = total_kb / (1024 * 1024)
    avail_gib = avail_kb / (1024 * 1024)
    used_pct = ((total_kb - avail_kb) / total_kb) * 100.0
    return total_gib, avail_gib, used_pct


def _detect_wsl_host_ip() -> str | None:
    ok, line = _run_cmd(["ip", "route", "show", "default"])
    if not ok or not line:
        return None
    parts = line.split()
    if "via" in parts:
        idx = parts.index("via")
        if idx + 1 < len(parts):
            return parts[idx + 1]
    return None


def _check_git_repo(path: Path) -> tuple[str, str]:
    if not (path / ".git").exists():
        return "FAIL", f"missing ({path})"
    ok, commit = _run_cmd(["git", "-C", str(path), "rev-parse", "--short", "HEAD"])
    ok_branch, branch = _run_cmd(
        ["git", "-C", str(path), "rev-parse", "--abbrev-ref", "HEAD"]
    )
    if not ok:
        return "WARN", f"git error in {path}"
    branch_str = branch if ok_branch else "?"
    return "OK", f"{branch_str}@{commit} ({path})"


def _check_qdrant(settings: Settings) -> tuple[str, str]:
    url = settings.qdrant_url.rstrip("/")
    try:
        t0 = time.perf_counter()
        resp = httpx.get(f"{url}/readyz", timeout=2.5)
        ms = (time.perf_counter() - t0) * 1000.0
        if resp.status_code == 200:
            col_resp = httpx.get(f"{url}/collections", timeout=2.5)
            cols = []
            if col_resp.status_code == 200:
                cols = [
                    c["name"]
                    for c in col_resp.json().get("result", {}).get("collections", [])
                ]
            return "OK", f"readyz 200 ({ms:.1f} ms) | collections={cols}"
        return "FAIL", f"HTTP {resp.status_code} at {url}/readyz"
    except Exception as exc:
        return "FAIL", f"unreachable at {url} ({exc.__class__.__name__})"


def _check_embedding_server(settings: Settings) -> tuple[str, str]:
    base = settings.embedding_base_url.rstrip("/")
    url = f"{base}/embeddings"
    payload = {
        "model": settings.embedding_model,
        "input": [f"{settings.embedding_query_prefix}quarterstaff freeze power charge"],
    }
    headers = {"Authorization": f"Bearer {settings.embedding_api_key}"}
    try:
        t0 = time.perf_counter()
        resp = httpx.post(url, json=payload, headers=headers, timeout=5.0)
        ms = (time.perf_counter() - t0) * 1000.0
        if resp.status_code != 200:
            return "WARN", f"HTTP {resp.status_code} at {url}: {resp.text[:120]}"
        data = resp.json().get("data", [])
        dim = len(data[0].get("embedding", [])) if data else 0
        warn = " [SLOW >250ms]" if ms > 250.0 else ""
        return "OK", f"dim={dim} in {ms:.1f} ms ({settings.embedding_model}){warn}"
    except Exception as exc:
        host_ip = _detect_wsl_host_ip()
        hint = f" | WSL host gateway={host_ip}" if host_ip else ""
        return (
            "WARN",
            f"not running/unreachable at {url} ({exc.__class__.__name__}){hint}",
        )


def run_doctor(probe_embedding: bool = True) -> int:
    """Run all Phase 0+ environment checks and print a compact status table."""
    settings = get_settings()
    rows: list[tuple[str, str, str]] = []
    has_fail = False

    # 1. WSL2 RAM monitor
    total_gib, avail_gib, used_pct = _read_meminfo_gib()
    ram_status = "OK" if used_pct < 75.0 else "WARN"
    ram_note = f"{avail_gib:.2f} / {total_gib:.2f} GiB free ({used_pct:.0f}% used)"
    if used_pct >= 75.0:
        ram_note += " [HIGH WSL2 RAM]"
    rows.append(("WSL2 Memory", ram_status, ram_note))

    # 2. Docker & Compose
    ok_d, ver_d = _run_cmd(["docker", "--version"])
    ok_c, ver_c = _run_cmd(["docker", "compose", "version"])
    if ok_d and ok_c:
        rows.append(("Docker / Compose", "OK", f"{ver_d} | {ver_c}"))
    else:
        has_fail = True
        rows.append(("Docker / Compose", "FAIL", f"docker={ver_d} | compose={ver_c}"))

    # 3. uv
    uv_bin = shutil.which("uv") or os.path.expanduser("~/.local/bin/uv")
    ok_uv, ver_uv = _run_cmd([uv_bin, "--version"])
    rows.append(("uv", "OK" if ok_uv else "WARN", ver_uv))

    # 4. Qdrant
    q_st, q_msg = _check_qdrant(settings)
    if q_st == "FAIL":
        has_fail = True
    rows.append(("Qdrant", q_st, q_msg))

    # 5. Upstream vendor repos
    pob_st, pob_msg = _check_git_repo(settings.pob2_repo_dir)
    ns_st, ns_msg = _check_git_repo(settings.neversink_repo_dir)
    if pob_st == "FAIL" or ns_st == "FAIL":
        has_fail = True
    rows.append(("PoB2 Upstream Repo", pob_st, pob_msg))
    rows.append(("NeverSink Upstream Repo", ns_st, ns_msg))

    # 6. Windows export paths (optional convenience)
    pob_win_ok = settings.pob2_win_builds_dir.is_dir()
    rows.append(
        (
            "Windows PoB2 Builds Dir",
            "OK" if pob_win_ok else "WARN",
            str(settings.pob2_win_builds_dir)
            if pob_win_ok
            else f"not visible ({settings.pob2_win_builds_dir})",
        )
    )

    # 7. SQLite FTS5
    import sqlite3

    try:
        con = sqlite3.connect(":memory:")
        con.execute("CREATE VIRTUAL TABLE _t USING fts5(x)")
        con.close()
        rows.append(("Python SQLite + FTS5", "OK", f"SQLite {sqlite3.sqlite_version}"))
    except Exception as exc:
        has_fail = True
        rows.append(("Python SQLite + FTS5", "FAIL", str(exc)))

    # 8. Embedding server (llama-server / LM Studio / Ollama)
    if probe_embedding:
        e_st, e_msg = _check_embedding_server(settings)
        rows.append(("Embedding Server", e_st, e_msg))

    table = Table(title="PoE2 Workbench Doctor")
    table.add_column("Check", style="bold")
    table.add_column("Status")
    table.add_column("Details")

    style_map = {"OK": "green", "WARN": "yellow", "FAIL": "red"}
    for name, status, detail in rows:
        table.add_row(name, f"[{style_map[status]}]{status}[/{style_map[status]}]", detail)

    console.print(table)
    return 1 if has_fail else 0
