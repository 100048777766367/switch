"""Bodhi Switch Engine v2.0 — Automated Pass/Quarantine Router driven by Verify, Clean & Atlas Telemetry."""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

OWNER = os.environ.get("REPO_OWNER", "100048777766367")


def fetch_raw_json(repo: str, path: str) -> dict[str, Any] | None:
    url = f"https://raw.githubusercontent.com/{OWNER}/{repo}/main/{path}"
    req = urllib.request.Request(url, headers={"User-Agent": "Bodhi-Switch-Router/2.0"})
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                return data if isinstance(data, dict) else None
    except Exception as exc:
        print(f"⚠️ [SWITCH] Không tải được {repo}/{path}: {exc}")
    return None


def compute_routing(
    verify_cert: dict[str, Any] | None,
    atlas_health: dict[str, Any] | None,
) -> dict[str, Any]:
    target = (verify_cert or {}).get("target_repo", "retina")
    certified = bool((verify_cert or {}).get("certified", False))
    blockers = list((verify_cert or {}).get("blockers") or [])
    warnings = list((verify_cert or {}).get("warnings") or [])

    if verify_cert is None:
        primary_route = "🟡 HOLD_AWAITING_VERIFY"
    elif certified and not blockers:
        primary_route = "🟢 ROUTE_TO_RELEASE"
    else:
        primary_route = "🔴 ROUTE_TO_QUARANTINE"

    summary = (atlas_health or {}).get("summary") or {}
    fleet_failing = list(summary.get("failing_nodes") or [])
    fleet_ghosts = list(summary.get("ghost_nodes") or [])

    quarantine_queue: list[dict[str, Any]] = []
    if primary_route == "🔴 ROUTE_TO_QUARANTINE":
        quarantine_queue.append({"repo": target, "severity": "CRITICAL", "reasons": blockers})
    for repo in fleet_failing:
        quarantine_queue.append({"repo": repo, "severity": "CRITICAL", "reasons": ["CI failure detected by Atlas v3.1"]})
    for repo in fleet_ghosts:
        quarantine_queue.append({"repo": repo, "severity": "WARNING", "reasons": ["Ghost node (>72h silent) detected by Atlas v3.1"]})

    return {
        "target_repo": target,
        "primary_route": primary_route,
        "verify_decision": (verify_cert or {}).get("decision", "MISSING"),
        "warnings_for_rework": warnings,
        "quarantine_queue_count": len(quarantine_queue),
        "quarantine_queue": quarantine_queue,
        "fleet_release_ready": len(fleet_failing) == 0 and len(fleet_ghosts) == 0,
    }


def main() -> dict[str, Any]:
    verify_cert = fetch_raw_json("verify", "synapses/verify_certificate.json")
    atlas_health = fetch_raw_json("atlas", "synapses/health_report.json")
    routing = compute_routing(verify_cert, atlas_health)

    Path("synapses").mkdir(parents=True, exist_ok=True)
    state_file = Path("synapses/state.json")
    prev_epoch = 0
    if state_file.is_file():
        try:
            prev_epoch = int(json.loads(state_file.read_text(encoding="utf-8")).get("generation_epoch", 0))
        except Exception:
            pass
    epoch = prev_epoch + 1
    ts = int(time.time())
    utc_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    cid = hashlib.shake_256(f"switch_v2_{epoch}_{routing['primary_route']}_{routing['quarantine_queue_count']}".encode("utf-8")).hexdigest(64)

    routing.update({"contract": "bodhi.switch.v2", "epoch": epoch, "timestamp": ts, "updated_utc": utc_str, "quantum_cid": cid})
    Path("synapses/switch_routing.json").write_text(json.dumps(routing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    state_file.write_text(
        json.dumps({"generation_epoch": epoch, "last_timestamp": ts, "updated_utc": utc_str, "primary_route": routing["primary_route"], "quarantine_queue_count": routing["quarantine_queue_count"], "quantum_cid": cid}, indent=4, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    Path("synapse_forward.json").write_text(
        json.dumps({"contract": "bodhi.switch.v2", "identity": f"{OWNER}/switch", "epoch": epoch, "timestamp": ts, "primary_route": routing["primary_route"], "quarantine_queue_count": routing["quarantine_queue_count"], "cid": cid}, indent=4, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    readme = f"""# 🔀 BODHI SWITCH v2.0 — TRẠM BẺ GHI ĐIỀU TUYẾN TỰ ĐỘNG (RELEASE ↔ QUARANTINE)

> **Hợp đồng:** `bodhi.switch.v2` | **Kỷ nguyên:** `#{epoch}` | **Cập nhật:** `{utc_str}`
> **Tuyến chính (`{routing['target_repo']}`):** **{routing['primary_route']}** | **Hàng đợi cách ly:** `{routing['quarantine_queue_count']}`

| Tín Hiệu Đầu Vào | Trạng Thái Live |
| :--- | :---: |
| **Chứng chỉ `verify`** | `{routing['verify_decision']}` |
| **Toàn đàn `atlas` sẵn sàng phát hành** | `{'🟢 YES (0 fail, 0 ghost)' if routing['fleet_release_ready'] else '🔴 NO'}` |
| **Hàng đợi `quarantine`** | `{routing['quarantine_queue_count']} mục` |
"""
    Path("README.md").write_text(readme, encoding="utf-8", newline="\n")
    print(f"🔀 [SWITCH v2.0] {routing['target_repo']} -> {routing['primary_route']} (Quarantine queue: {routing['quarantine_queue_count']}).")
    return routing


if __name__ == "__main__":
    main()
