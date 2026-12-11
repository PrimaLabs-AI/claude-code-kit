#!/usr/bin/env python3
"""PrimaLabs metrics for Claude Code sessions.

Reads the Claude Code session transcript (JSONL) and prices every model response
with PrimaLabs prices from /v1/models (cached by prima-claude), then compares the
same token counts with a Claude list-price baseline.

Used two ways:
  statusline mode: Claude Code pipes its status JSON on stdin (has transcript_path).
  report mode:     prima-report [transcript.jsonl] prints a per-query table.

Standard library only. Never reads or prints the API key.
"""
from __future__ import annotations

import glob
import json
import os
import sys
from datetime import datetime

CACHE_DIR = os.path.expanduser(os.environ.get("PRIMA_CACHE_DIR", "~/.cache/primalabs"))
PRICES_FILE = os.path.join(CACHE_DIR, "models.json")

# Claude list prices, USD per million tokens: input, 5m cache write, cache read, output.
# Source: platform.claude.com/docs/en/about-claude/pricing, read 2026-12-10.
BASELINES = {
    "opus-5-5": ("Claude Opus 5.5", 4.00, 5.00, 0.20, 20.00),
    "sonnet-5-5": ("Claude Sonnet 5.5", 2.00, 2.50, 0.10, 10.00),
    "haiku-5-5": ("Claude Haiku 5.5", 0.10, 0.125, 0.01, 0.50),  # prompts up to 100K tokens
}
DEFAULT_BASELINE = "opus-5-5"


# ---------- prices ----------

def load_prima_prices() -> dict[str, tuple[float, float, float]]:
    """model id -> (input, cache read, output) in USD per token, from the cached /v1/models."""
    try:
        with open(PRICES_FILE) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    out = {}
    for m in data.get("data", []):
        p = m.get("pricing") or {}
        try:
            inp = float(p.get("prompt") or 0)
            out[m["id"]] = (
                inp,
                float(p.get("input_cache_read") or inp),
                float(p.get("completion") or 0),
            )
        except (TypeError, ValueError, KeyError):
            continue
    return out


def baseline() -> tuple[str, float, float, float, float]:
    key = os.environ.get("PRIMA_BASELINE", DEFAULT_BASELINE)
    name, i, w, r, o = BASELINES.get(key, BASELINES[DEFAULT_BASELINE])
    return name, i / 1e6, w / 1e6, r / 1e6, o / 1e6


# ---------- transcript parsing ----------

def _ts(s: str | None) -> float | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _read_jsonl(path: str) -> list[dict]:
    rows = []
    try:
        with open(path, errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return rows


def _is_user_prompt(e: dict) -> bool:
    """A prompt the person typed, not a tool result or a meta/command entry."""
    if e.get("type") != "user" or e.get("isMeta") or e.get("isSidechain"):
        return False
    content = (e.get("message") or {}).get("content")
    if isinstance(content, str):
        return not content.startswith("<command-") and not content.startswith("<local-command")
    if isinstance(content, list):
        return any(isinstance(b, dict) and b.get("type") == "text" for b in content) and not any(
            isinstance(b, dict) and b.get("type") == "tool_result" for b in content
        )
    return False


def parse_session(transcript: str) -> tuple[list[dict], list[dict]]:
    """Return (responses, queries).

    responses: one per API response (de-duplicated by message.id), with usage,
               model, start/end time and the query it belongs to.
    queries:   one per prompt the person typed.
    Subagent transcripts next to the main file are included when present.
    """
    files = [transcript]
    stem = os.path.splitext(transcript)[0]
    files += sorted(glob.glob(os.path.join(stem, "subagents", "*.jsonl")))

    responses: dict[str, dict] = {}
    queries: list[dict] = []
    for path in files:
        is_main = path == transcript
        prev_ts = None
        query_idx = -1 if is_main else None
        for e in _read_jsonl(path):
            ts = _ts(e.get("timestamp"))
            if is_main and _is_user_prompt(e):
                content = e["message"]["content"]
                text = content if isinstance(content, str) else " ".join(
                    b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
                )
                queries.append({"text": text.strip().replace("\n", " "), "ts": ts})
                query_idx = len(queries) - 1
            msg = e.get("message") or {}
            if e.get("type") == "assistant" and isinstance(msg.get("usage"), dict) and msg.get("id"):
                mid = msg["id"]
                u = msg["usage"]
                r = responses.get(mid)
                if r is None:
                    r = responses[mid] = {
                        "model": msg.get("model") or "",
                        "start": prev_ts,
                        "end": ts,
                        "query": query_idx if query_idx is not None and query_idx >= 0 else None,
                        "subagent": not is_main or bool(e.get("isSidechain")),
                        "in": 0, "cache_read": 0, "cache_write": 0, "out": 0,
                    }
                # The same response can be written as several lines: keep the largest counts.
                r["in"] = max(r["in"], int(u.get("input_tokens") or 0))
                r["cache_read"] = max(r["cache_read"], int(u.get("cache_read_input_tokens") or 0))
                r["cache_write"] = max(r["cache_write"], int(u.get("cache_creation_input_tokens") or 0))
                r["out"] = max(r["out"], int(u.get("output_tokens") or 0))
                if ts is not None:
                    r["end"] = ts
            if e.get("type") == "user" and ts is not None:
                # The next model call starts after the prompt or tool result that precedes it.
                prev_ts = ts
    return list(responses.values()), queries


# ---------- costing ----------

def cost_response(r: dict, prices: dict) -> float | None:
    p = prices.get(r["model"])
    if p is None:
        return None
    inp, cread, out = p
    # PrimaLabs bills uncached input at the input rate; we price cache writes as input.
    return (r["in"] + r["cache_write"]) * inp + r["cache_read"] * cread + r["out"] * out


def cost_baseline(r: dict) -> float:
    _, i, w, rd, o = baseline()
    return r["in"] * i + r["cache_write"] * w + r["cache_read"] * rd + r["out"] * o


def speed(r: dict) -> float | None:
    if r["start"] is None or r["end"] is None or r["out"] <= 0:
        return None
    dur = r["end"] - r["start"]
    return r["out"] / dur if dur > 0.2 else None


def summarize(responses: list[dict], queries: list[dict], prices: dict) -> dict:
    tot_in = sum(r["in"] + r["cache_write"] for r in responses)
    tot_read = sum(r["cache_read"] for r in responses)
    tot_out = sum(r["out"] for r in responses)
    costs = [cost_response(r, prices) for r in responses]
    unpriced = sorted({r["model"] for r, c in zip(responses, costs) if c is None and r["model"]})
    prima = sum(c for c in costs if c is not None)
    base = sum(cost_baseline(r) for r, c in zip(responses, costs) if c is not None)
    # Speed of the last reply long enough to measure (short tool-call turns are mostly time to first token).
    last_speed = next((s for s in (speed(r) for r in reversed(responses) if r["out"] >= 200) if s), None)
    return {
        "responses": len(responses),
        "queries": len(queries),
        "input": tot_in,
        "cache_read": tot_read,
        "output": tot_out,
        "cache_hit": (tot_read / (tot_in + tot_read)) if (tot_in + tot_read) else None,
        "prima_cost": prima,
        "baseline_cost": base,
        "unpriced_models": unpriced,
        "last_speed": last_speed,
        "model": responses[-1]["model"] if responses else "",
    }


def fmt_usd(x: float) -> str:
    return f"${x:.4f}" if x < 0.01 else f"${x:.3f}" if x < 1 else f"${x:.2f}"


# ---------- modes ----------

def statusline(raw: str) -> str:
    try:
        st = json.loads(raw or "{}")
    except ValueError:
        st = {}
    transcript = st.get("transcript_path") or ""
    model_id = ((st.get("model") or {}).get("id")) or os.environ.get("ANTHROPIC_MODEL", "")
    short = model_id.split("/")[-1] or "?"
    responses, queries = ([], [])
    if transcript and os.path.exists(transcript):
        responses, queries = parse_session(transcript)
    if not responses:
        # Fallback on documented fields only: the last call's usage and Claude Code's own cache ratio.
        cu = (st.get("context_window") or {}).get("current_usage") or {}
        hit = (st.get("prompt_cache") or {}).get("hit_ratio")
        if not cu and hit is None:
            return f"PrimaLabs {short} | waiting for first reply"
        parts = [f"PrimaLabs {short}"]
        if isinstance(hit, (int, float)):
            parts.append(f"cache {hit * 100 if hit <= 1 else hit:.0f}%")
        parts.append(f"last call {int(cu.get('output_tokens') or 0):,} out tokens")
        return " | ".join(parts)
    prices = load_prima_prices()
    s = summarize(responses, queries, prices)
    # Most important first, kept short: Claude Code cuts the line at the terminal width.
    parts = [f"PrimaLabs {short if model_id else s['model'].split('/')[-1]}"]
    if prices:
        per_q = s["prima_cost"] / s["queries"] if s["queries"] else s["prima_cost"]
        parts.append(f"{fmt_usd(per_q)}/query, {fmt_usd(s['prima_cost'])} total")
        name = baseline()[0].replace("Claude ", "")
        if s["baseline_cost"] > 0:
            delta = (s["prima_cost"] - s["baseline_cost"]) / s["baseline_cost"] * 100
            parts.append(f"vs {name} {fmt_usd(s['baseline_cost'])} ({delta:+.0f}%)")
    else:
        parts.append("no prices cached: start with prima-claude")
    if s["cache_hit"] is not None:
        parts.append(f"cache {s['cache_hit'] * 100:.0f}%")
    if s["last_speed"]:
        parts.append(f"{s['last_speed']:.0f} tok/s")
    if s["unpriced_models"]:
        parts.append("unpriced: " + ",".join(m.split("/")[-1] for m in s["unpriced_models"]))
    return " | ".join(parts)


def latest_transcript(cwd: str) -> str | None:
    slug = cwd.replace("/", "-").replace(".", "-").replace("_", "-")
    config = os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude"))
    cands = glob.glob(os.path.join(config, "projects", slug, "*.jsonl"))
    if not cands:
        cands = glob.glob(os.path.join(config, "projects", "*", "*.jsonl"))
    return max(cands, key=os.path.getmtime) if cands else None


def report(path: str | None) -> int:
    path = path or latest_transcript(os.getcwd())
    if not path or not os.path.exists(path):
        print("No Claude Code transcript found. Pass the path: prima-report <session.jsonl>")
        return 1
    prices = load_prima_prices()
    responses, queries = parse_session(path)
    if not responses:
        print(f"No model responses in {path}")
        return 1
    bname = baseline()[0]
    print(f"Session: {path}")
    print(f"Baseline: {bname} list prices (same token counts; an estimate, tokenizers differ)\n")
    hdr = f"{'#':>2}  {'query':<38} {'calls':>5} {'input':>9} {'cached':>9} {'output':>8} {'cache':>6} {'cost':>9} {'baseline':>9} {'tok/s':>6} {'s/call':>7}"
    print(hdr)
    print("-" * len(hdr))
    groups: dict[int | None, list[dict]] = {}
    for r in responses:
        groups.setdefault(r["query"], []).append(r)
    order = sorted(k for k in groups if k is not None) + ([None] if None in groups else [])
    for k in order:
        rs = groups[k]
        label = (queries[k]["text"] if k is not None and k < len(queries) else "(before first prompt)")[:38]
        inp = sum(r["in"] + r["cache_write"] for r in rs)
        rd = sum(r["cache_read"] for r in rs)
        out = sum(r["out"] for r in rs)
        cs = [cost_response(r, prices) for r in rs]
        c = sum(x for x in cs if x is not None)
        b = sum(cost_baseline(r) for r, x in zip(rs, cs) if x is not None)
        # Model time only: each call runs from the prompt or tool result before it to its last line,
        # so tool run time is excluded and the wait before the first token is included.
        timed = [(r["out"], r["end"] - r["start"]) for r in rs
                 if r["start"] is not None and r["end"] is not None and r["end"] - r["start"] > 0.2]
        secs = sum(d for _, d in timed)
        tps = sum(o for o, _ in timed) / secs if secs else 0
        spc = f"{secs / len(timed):.1f}" if timed else "-"
        hit = f"{rd / (inp + rd) * 100:.0f}%" if inp + rd else "-"
        print(f"{(k + 1) if k is not None else '-':>2}  {label:<38} {len(rs):>5} {inp:>9,} {rd:>9,} {out:>8,} {hit:>6} {fmt_usd(c):>9} {fmt_usd(b):>9} {tps:>6.0f} {spc:>7}")
    s = summarize(responses, queries, prices)
    print("-" * len(hdr))
    hit = f"{s['cache_hit'] * 100:.1f}%" if s["cache_hit"] is not None else "-"
    print(f"Total: {s['queries']} queries, {s['responses']} model calls, cache hit {hit}")
    print(f"PrimaLabs cost {fmt_usd(s['prima_cost'])}  |  same tokens on {bname} {fmt_usd(s['baseline_cost'])}", end="")
    if s["baseline_cost"]:
        print(f"  ({(s['prima_cost'] - s['baseline_cost']) / s['baseline_cost'] * 100:+.0f}%)")
    else:
        print()
    if s["queries"]:
        print(f"Cost per query {fmt_usd(s['prima_cost'] / s['queries'])}")
    priced = [r for r in responses if cost_response(r, prices) is not None]
    if priced:
        print("\nSame token counts at each Claude list price (estimate; tokenizers and turn counts differ):")
        for key, (name, i, w, rd, o) in BASELINES.items():
            b = sum(r["in"] * i / 1e6 + r["cache_write"] * w / 1e6 + r["cache_read"] * rd / 1e6 + r["out"] * o / 1e6 for r in priced)
            delta = f"{(s['prima_cost'] - b) / b * 100:+.0f}%" if b else "-"
            print(f"  {name:<18} {fmt_usd(b):>9}   PrimaLabs vs this: {delta}")
    if s["unpriced_models"]:
        print("Not priced (model not in cached /v1/models): " + ", ".join(s["unpriced_models"]))
    if not prices:
        print("No PrimaLabs prices cached: run prima-claude once to fetch them.")
    print("\ntok/s and s/call count model time per call, including the wait before the first token; tool run time is excluded.")
    print("The dashboard is the billing record; these figures are estimates from the Claude Code log.")
    return 0


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "statusline":
        print(statusline(sys.stdin.read()))
        return 0
    if len(sys.argv) > 1 and sys.argv[1] == "report":
        return report(sys.argv[2] if len(sys.argv) > 2 else None)
    print("usage: prima_metrics.py statusline < status.json | prima_metrics.py report [session.jsonl]")
    return 2


if __name__ == "__main__":
    sys.exit(main())
