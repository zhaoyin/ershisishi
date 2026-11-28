"""证据块与 JSON 输出。格式与旧技能逐字兼容，DSH/agent 依赖它。"""
from __future__ import annotations

import json

from .search import Evidence


def citation(ev: Evidence) -> str:
    parts = [ev.book]
    if ev.juan:
        parts.append(ev.juan)
    label = (ev.juan_label or "").strip()
    if label.startswith(ev.juan or ""):
        label = label[len(ev.juan or ""):].lstrip("· 　")
    label = label.split(" ", 1)[0]
    if label and label not in parts:
        parts.append(label)
    return "《" + "·".join(parts) + "》"


def render(evs: list[Evidence], header: str = "", verdict: str = "") -> str:
    lines: list[str] = []
    if header:
        lines.append(header)
    if not evs:
        lines.append("判定：无据（本库未载，禁止凭记忆作答）")
        return "\n".join(lines)
    for i, ev in enumerate(evs, 1):
        lines.append(
            f"[E{i}] {citation(ev)} {ev.path}:{ev.line_start}-{ev.line_end} [{ev.kind}]"
        )
        for seg in ev.text.split("\n"):
            lines.append("     " + seg)
    if verdict:
        lines.append(verdict)
    return "\n".join(lines)


def to_dict(ev: Evidence) -> dict:
    return {
        "book": ev.book, "code": ev.code, "path": ev.path, "juan": ev.juan,
        "juan_label": ev.juan_label, "category": ev.category,
        "line_start": ev.line_start, "line_end": ev.line_end,
        "kind": ev.kind, "text": ev.text,
    }


def to_json(evs: list[Evidence], **extra) -> str:
    payload = {"evidence": [to_dict(e) for e in evs]}
    payload.update(extra)
    return json.dumps(payload, ensure_ascii=False, indent=2)
