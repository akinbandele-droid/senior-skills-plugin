#!/usr/bin/env python3
"""model-router: pick the right Claude model tier for each task, and measure what it saves.

Stdlib only; Linux, macOS and Windows (Python 3.8+).

Commands:
    classify TEXT...   route a task description -> tier, agent, effort, reasons (add --json)
    hook               UserPromptSubmit hook: prints a one-line routing hint into Claude's context
    usage              token + estimated cost report per model from Claude Code transcripts
    tiers              print the tier table (models, agents, effort, prices)

Tiers (cheapest -> most capable):
    quick     haiku   effort low     lookups, search, summaries, mechanical edits, formatting
    standard  sonnet  effort medium  everyday coding with a clear spec, tests, docs, refactors
    deep      opus    effort high    architecture, hard debugging, security, ambiguous trade-offs
    frontier  fable   effort high    only on explicit request, or after `deep` has failed
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

VERSION = "1.0.0"

TIERS = {
    "quick":    {"alias": "haiku",  "agent": "quick-worker",      "effort": "low"},
    "standard": {"alias": "sonnet", "agent": "standard-worker",   "effort": "medium"},
    "deep":     {"alias": "opus",   "agent": "deep-reasoner",     "effort": "high"},
    "frontier": {"alias": "fable",  "agent": "frontier-reasoner", "effort": "high"},
}
ORDER = ["quick", "standard", "deep", "frontier"]

# First-party API list prices, USD per million tokens (input, output, cache read).
# Snapshot 2026-11-03 — check current prices before relying on the totals. Cache writes are
# estimated at 1.25x input (5-minute) and 2x input (1-hour).
PRICES = {
    "claude-fable-5-2":  (8.00, 40.00, 0.20),
    "claude-mythos-5-2": (8.00, 40.00, 0.20),
    "claude-fable-5-1":  (10.00, 50.00, None),
    "claude-fable-5":    (10.00, 50.00, None),
    "claude-opus-5-5":   (4.00, 20.00, 0.20),
    "claude-opus-5":     (5.00, 25.00, None),
    "claude-opus-4-8":   (5.00, 25.00, None),
    "claude-opus-4-7":   (5.00, 25.00, None),
    "claude-opus-4-6":   (5.00, 25.00, None),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-sonnet-5":   (2.00, 10.00, None),
    "claude-sonnet-4-6": (3.00, 15.00, None),
    "claude-haiku-5-5":  (0.10, 0.50, None),
    "claude-haiku-4-5":  (1.00, 5.00, None),
}

# --------------------------------------------------------------------------- classification
# Each rule: (regex, weight, reason). Patterns are matched case-insensitively on the prompt.

DEEP = [
    (r"\barchitect(ure|ural)?\b|\bsystem design\b|\bdesign (the|a|an) (system|service|schema|api)\b", 3, "architecture/design"),
    (r"\btrade-?offs?\b|\bpros and cons\b|\bwhich approach\b|\bshould we (use|go with|migrate)\b", 2, "weighing trade-offs"),
    (r"\brace condition|deadlock|memory leak|heisenbug|intermittent(ly)?|flaky|non-?deterministic\b", 3, "hard-to-reproduce bug"),
    (r"\broot cause\b|\bwhy (does|is|did|would)\b.*\b(fail|crash|break|hang|slow|wrong)", 2, "root-cause analysis"),
    (r"\bsecurity (review|audit|risks?|implications?|impact|issues?|posture)\b|\bthreat model|\bvulnerab|\bexploit|\bauth(entication|orization)? (flow|bypass)|\bcrypto(graph)?", 3, "security-sensitive"),
    (r"\bconcurren(t|cy)\b|\bdistributed\b|\bconsensus\b|\btransaction(al)? isolation\b|\bconsisten(cy|t) model\b", 2, "concurrency/distributed systems"),
    (r"\bmigrat(e|ion)\b.*\b(database|schema|production|prod|framework|monolith)\b", 2, "risky migration"),
    (r"\bperformance (regression|issue|problem)|\bbottleneck|\bprofil(e|ing)\b|\boptimi[sz]e .*(query|latency|throughput)", 2, "performance diagnosis"),
    (r"\b(plan|strategy|roadmap|rfc|design doc|adr)\b", 1, "planning"),
    (r"\balgorithm|\bcomplexity\b|\bprove\b|\bproof\b|\bformal(ly)?\b|\binvariant", 2, "algorithmic reasoning"),
    (r"\bthink (hard|deeply|carefully)|\bultrathink\b|\bvery carefully\b|\bbe thorough\b", 3, "user asked for deep thinking"),
    (r"\brefactor (the )?(whole|entire)|\brewrite (the )?(whole|entire)|\bacross (the )?(codebase|repo|monorepo)", 2, "large cross-cutting change"),
    (r"\bproduction (incident|outage|down)|\bdata loss\b|\bcorrupt(ed|ion)\b", 3, "high-stakes incident"),
    (r"\breview (this|the|my) (pr|pull request|design|architecture)", 2, "substantive review"),
    (r"\b(assess|evaluate|critique|judge)\b.*\b(risk|impact|design|approach|quality|options?)\b", 1, "judgement call"),
]

STANDARD = [
    (r"\bimplement|\bbuild\b|\bcreate (a|an|the)?\s*(new )?(feature|endpoint|component|page|function|class|module|script|cli|api)", 2, "implementation"),
    (r"\badd (a|an|the)?\s*(new )?(feature|endpoint|route|field|column|option|flag|test|validation|button|page)", 2, "feature addition"),
    (r"\bwrite (unit |integration |e2e )?tests?\b|\btest coverage\b", 2, "writing tests"),
    (r"\bfix (the|this|a)?\s*(bug|error|failing|issue|test)|\bdebug\b|\bnot working\b|\bthrows?\b|\bexception\b|\berror\b", 1, "bug fixing"),
    (r"\brefactor\b|\bclean ?up\b|\bextract (a |the )?(function|method|component)", 1, "refactoring"),
    (r"\bdocument(ation)?\b|\breadme\b|\bdocstring", 1, "documentation"),
    (r"\bupdate\b|\bmodify\b|\bchange\b|\bintegrate\b|\bconnect\b|\bwire up\b", 1, "code change"),
    (r"\bsql\b|\bquery\b|\bregex\b|\bdockerfile\b|\bci\b|\bpipeline\b|\bworkflow\b", 1, "technical artifact"),
]

QUICK = [
    (r"^\s*(where|what|which|how many|list|show|find|locate|grep|search)\b", 2, "lookup/search question"),
    (r"\bwhere is\b|\bfind (all|every|the)\b|\blist (all|the|every)\b|\bwhich files?\b|\bsearch (for|the)\b", 2, "search/lookup"),
    (r"\bsummari[sz]e|\btl;?dr\b|\bgist\b|\boverview of\b", 2, "summarising"),
    (r"\brename\b|\btypo\b|\bspelling\b|\bformat(ting)?\b|\blint\b|\bprettier\b|\bindent", 2, "mechanical edit"),
    (r"\bconvert\b.*\b(json|yaml|csv|toml|xml|markdown)\b|\btranslate\b", 2, "format conversion"),
    (r"\bcommit message\b|\bchangelog\b|\bbump (the )?version\b|\bgitignore\b", 2, "routine housekeeping"),
    (r"\bexplain (this|that|the) (line|function|error|snippet|command)\b|\bwhat does .{1,40} (do|mean)\b", 1, "small explanation"),
    (r"\badd (a )?comment|\bremove (unused|dead)|\bsort (the )?imports\b|\bboilerplate\b", 2, "small mechanical change"),
    (r"\bcount\b|\bhow many lines\b|\bstatus\b|\bversion of\b", 1, "simple fact"),
]

FRONTIER = [
    (r"\bfable\b|\bmythos\b|\bmost capable model\b|\bbest (possible )?model\b|\bstrongest model\b", 5, "user asked for the most capable model"),
    (r"\bstill (failing|broken|not working)\b|\btried everything\b|\bnothing works\b|\bstuck (on|for)\b.*\b(days|hours|weeks)\b", 2, "previous attempts failed"),
    (r"\bnovel\b|\bresearch(-grade)?\b|\bstate of the art\b|\bunsolved\b", 1, "frontier difficulty"),
]

BULK = (r"\b(all|every|each) (files?|modules?|tests?|endpoints?|logs?|records?)\b|\bentire (codebase|repo|project)\b"
        r"|\bacross (the )?(codebase|repo)\b|\bthousands?\b|\bhundreds?\b|\blog files?\b|\bwhole (repo|codebase)\b")

ALIAS_OVERRIDE = re.compile(r"\buse (haiku|sonnet|opus|fable)\b", re.I)


def _score(text: str, rules):
    total, reasons = 0, []
    for pat, weight, reason in rules:
        if re.search(pat, text, re.I | re.M):
            total += weight
            reasons.append(reason)
    return total, reasons


def classify(text: str) -> dict:
    text = text or ""
    words = len(text.split())
    override = ALIAS_OVERRIDE.search(text)
    if override:
        alias = override.group(1).lower()
        tier = {v["alias"]: k for k, v in TIERS.items()}[alias]
        return _result(tier, "high", ["user named the model (%s)" % alias], words, bulk=False)

    d, dr = _score(text, DEEP)
    s, sr = _score(text, STANDARD)
    q, qr = _score(text, QUICK)
    f, fr = _score(text, FRONTIER)

    # Length is a weak signal: long, multi-requirement prompts tend to be harder.
    if words > 250:
        d += 2; dr.append("long, multi-part request")
    elif words > 120:
        s += 1; sr.append("detailed request")
    elif words < 12 and not (d or s):
        q += 1; qr.append("short request")
    bullets = len(re.findall(r"(?m)^\s*(?:[-*]|\d+[.)])\s+", text))
    if bullets >= 5:
        d += 1; dr.append("%d separate requirements" % bullets)

    bulk = bool(re.search(BULK, text, re.I))

    if f >= 5 or (f >= 2 and d >= 3):
        tier, reasons = "frontier", fr + dr
    elif d >= 3 and d >= s:
        tier, reasons = "deep", dr
    elif d >= 2 and s == 0 and q == 0:
        tier, reasons = "deep", dr
    elif s >= q and s > 0:
        tier, reasons = "standard", sr + dr
    elif q > 0:
        tier, reasons = "quick", qr
    else:
        tier, reasons = "standard", ["no strong signal (default)"]

    top = max(d, s, q, f)
    second = sorted([d, s, q, f])[-2]
    confidence = "high" if top >= 4 and top - second >= 2 else ("medium" if top - second >= 1 else "low")
    return _result(tier, confidence, reasons, words, bulk)


def _result(tier, confidence, reasons, words, bulk):
    t = TIERS[tier]
    out = {
        "tier": tier, "model": t["alias"], "agent": t["agent"], "effort": t["effort"],
        "confidence": confidence, "reasons": list(dict.fromkeys(reasons))[:4], "words": words,
        "bulk_reading": bulk,
    }
    if bulk and tier in ("deep", "frontier", "standard"):
        out["split"] = "Scout with quick-worker (haiku) to gather/condense the material, then decide on %s." % t["alias"]
    return out


# --------------------------------------------------------------------------- hook


def current_model(transcript_path: str) -> str:
    """Model of the most recent assistant message, read from the transcript tail."""
    try:
        p = Path(transcript_path)
        with open(p, "rb") as fh:
            fh.seek(max(0, p.stat().st_size - 400_000))
            tail = fh.read().decode("utf-8", "replace").splitlines()
        for line in reversed(tail):
            if '"assistant"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            m = (d.get("message") or {}).get("model")
            if m and not m.startswith("<"):
                return m
    except OSError:
        pass
    return ""


def family(model: str) -> str:
    for fam in ("haiku", "sonnet", "opus", "fable", "mythos"):
        if fam in (model or ""):
            return "fable" if fam == "mythos" else fam
    return ""


def cmd_hook(args):
    if os.environ.get("MODEL_ROUTER_HINTS", "1").strip().lower() in ("0", "false", "off", "no"):
        return 0
    try:
        raw = sys.stdin.read()
        try:
            data = json.loads(raw) if raw.strip() else {}
        except ValueError:
            return 0
        prompt = data.get("prompt") or ""
        if not prompt.strip() or prompt.lstrip().startswith("/") and len(prompt.split()) == 1:
            return 0  # bare slash commands: nothing to route
        r = classify(prompt)
        main = family(current_model(data.get("transcript_path") or ""))
        hint = "[model-router] Task tier: %s (%s confidence; %s). " % (r["tier"], r["confidence"], ", ".join(r["reasons"][:2]) or "default")
        rank = {"haiku": 0, "sonnet": 1, "opus": 2, "fable": 3}
        want = rank[r["model"]]
        have = rank.get(main, -1)
        if have >= 0 and have > want:
            hint += ("Session runs %s: delegate self-contained, token-heavy parts to the %s agent (model %s, effort %s); "
                     "do short steps inline." % (main, r["agent"], r["model"], r["effort"]))
        elif have >= 0 and have < want:
            hint += ("Session runs %s but this looks %s-grade: hand the hard reasoning to the %s agent (model %s), "
                     "or tell the user once that `/model %s` would suit it." % (main, r["model"], r["agent"], r["model"], r["model"]))
        else:
            hint += "Session model fits; work inline."
        if r.get("split"):
            hint += " " + r["split"]
        print(hint)
    except Exception as exc:  # never break the user's prompt
        print("model-router hook error: %s" % exc, file=sys.stderr)
    return 0


# --------------------------------------------------------------------------- usage report


def claude_home() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude")).expanduser()


def price_for(model: str):
    if model in PRICES:
        return PRICES[model]
    for key in sorted(PRICES, key=len, reverse=True):
        if model.startswith(key):
            return PRICES[key]
    return None


def cmd_usage(args):
    root = claude_home() / "projects"
    files = sorted(root.rglob("*.jsonl")) if root.exists() else []
    if args.project:
        files = [f for f in files if args.project.lower() in str(f).lower()]
    if args.session:
        files = [f for f in files if args.session in str(f)]
    since = args.since or ""
    seen = {}
    for f in files:
        try:
            fh = open(f, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"usage"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if d.get("type") != "assistant" or (since and (d.get("timestamp") or "") < since):
                    continue
                m = d.get("message") or {}
                u = m.get("usage")
                model = m.get("model") or ""
                if not u or not model or model.startswith("<"):
                    continue
                key = (m.get("id"), d.get("requestId"))
                # streamed messages repeat once per content block; keep the last copy
                seen[key] = (model, u, "subagent" if ("subagents" in f.parts or d.get("isSidechain")) else "main")
    rows = {}
    for model, u, where in seen.values():
        r = rows.setdefault((model, where), {"calls": 0, "in": 0, "cw5": 0, "cw1h": 0, "cr": 0, "out": 0})
        r["calls"] += 1
        r["in"] += u.get("input_tokens") or 0
        cc = u.get("cache_creation") or {}
        cw = u.get("cache_creation_input_tokens") or 0
        h1 = cc.get("ephemeral_1h_input_tokens") or 0
        r["cw1h"] += h1
        r["cw5"] += max(0, cw - h1)
        r["cr"] += u.get("cache_read_input_tokens") or 0
        r["out"] += u.get("output_tokens") or 0
    if not rows:
        print("No usage found under %s." % root)
        return
    print("%-22s %-8s %6s %11s %11s %11s %10s %10s" % ("model", "where", "calls", "input", "cache read", "cache write", "output", "est. $"))
    total = 0.0
    unknown = False
    for (model, where), r in sorted(rows.items(), key=lambda kv: -kv[1]["out"]):
        p = price_for(model)
        if p:
            pin, pout, pcr = p
            pcr = pcr if pcr is not None else pin * 0.10
            cost = (r["in"] * pin + r["cw5"] * pin * 1.25 + r["cw1h"] * pin * 2 + r["cr"] * pcr + r["out"] * pout) / 1e6
            total += cost
            cost_s = "%.2f" % cost
        else:
            cost_s, unknown = "?", True
        print("%-22s %-8s %6d %11s %11s %11s %10s %10s" % (model[:22], where, r["calls"], _k(r["in"]), _k(r["cr"]),
                                                            _k(r["cw5"] + r["cw1h"]), _k(r["out"]), cost_s))
    print("Estimated total at API list prices: $%.2f%s" % (total, " (some models unpriced)" if unknown else ""))
    print("Note: estimate only (price snapshot 2026-11-03). Subscription plans are not billed per token; "
          "this still shows which model consumed your usage limits.")


def _k(n: int) -> str:
    return "%.1fM" % (n / 1e6) if n >= 1e6 else ("%.1fk" % (n / 1e3) if n >= 1e3 else str(n))


def cmd_tiers(args):
    print("%-9s %-7s %-18s %-7s %s" % ("tier", "model", "agent", "effort", "list price in/out per MTok"))
    current = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5", "fable": "claude-fable-5-2"}
    for tier in ORDER:
        t = TIERS[tier]
        pin, pout, _ = PRICES[current[t["alias"]]]
        print("%-9s %-7s %-18s %-7s $%.2f / $%.2f" % (tier, t["alias"], t["agent"], t["effort"], pin, pout))


def cmd_classify(args):
    r = classify(" ".join(args.text) if args.text else sys.stdin.read())
    if args.json:
        print(json.dumps(r, indent=1))
        return
    print("tier: %s  →  model %s, agent %s, effort %s  (confidence %s)" % (r["tier"], r["model"], r["agent"], r["effort"], r["confidence"]))
    print("why : %s" % (", ".join(r["reasons"]) or "-"))
    if r.get("split"):
        print("tip : %s" % r["split"])


def main(argv=None):
    p = argparse.ArgumentParser(prog="route", description="Route tasks to the right Claude model tier.")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("classify", help="classify a task description")
    s.add_argument("text", nargs="*"); s.add_argument("--json", action="store_true"); s.set_defaults(fn=cmd_classify)
    sub.add_parser("hook", help="UserPromptSubmit hook entry").set_defaults(fn=cmd_hook)
    s = sub.add_parser("usage", help="token/cost report per model from transcripts")
    s.add_argument("--project"); s.add_argument("--session"); s.add_argument("--since", help="YYYY-MM-DD")
    s.set_defaults(fn=cmd_usage)
    sub.add_parser("tiers", help="print the tier table").set_defaults(fn=cmd_tiers)
    args = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    return args.fn(args) or 0


if __name__ == "__main__":
    sys.exit(main())
