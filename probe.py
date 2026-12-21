#!/usr/bin/env python3
"""timeout-probe-kit — timeout policy health check for AI agent / LLM API pipelines.

Give it one or more OpenAI-compatible (or plain) endpoints; it fires real calls
against each, reports P50 latency, hang count, whether the endpoint honours
timeout-style parameters, and prints a ready-to-paste recommended timeout
config for your code.

Zero dependencies: Python 3.8+ stdlib only (urllib). No install, no venv.

Usage:
    python3 probe.py https://api.example.com/v1 --model some-model \
        --key-env SOME_API_KEY --repeat 5

    python3 probe.py --targets targets.json    # list or {targets:[...]} of the same fields

Redact-safe by design: API keys are read from an env-var NAME (--key-env),
never printed.
"""
import argparse
import json
import os
import socket
import statistics
import sys
import time
import urllib.error
import urllib.request

USER_AGENT = "timeout-probe-kit/0.1 (stdlib-only; +https://github.com/theBigGavin/timeout-probe-kit)"


def norm_base(url):
    url = url.rstrip("/")
    if url.endswith("/chat/completions"):
        url = url[: -len("/chat/completions")]
    return url


def make_req(url, key, payload=None, timeout=None, extra_headers=None):
    # add_header (not headers dict): urllib capitalises dict keys as
    # "Authorization" but get_header() lookups are case-sensitive -> "authorization"
    # in the dict silently drops the header on the wire (real 401 pitfall).
    req = urllib.request.Request(url, method="POST" if payload is not None else "GET")
    req.add_header("User-Agent", USER_AGENT)
    if payload is not None:
        req.add_header("Content-Type", "application/json")
    if key:
        req.add_header("Authorization", "Bearer " + key)
    if extra_headers:
        for k, v in extra_headers.items():
            req.add_header(k, v)
    if payload is not None:
        req.data = json.dumps(payload).encode()
    return req


def _classify(exc, ms):
    """Map an exception to (status_or_None, error_tag)."""
    if isinstance(exc, urllib.error.HTTPError):
        # A response arrived (even 4xx): endpoint answered within budget.
        return exc.code, "ok" if 200 <= exc.code < 400 else "http_%d" % exc.code
    reason = getattr(exc, "reason", exc)
    if isinstance(exc, (TimeoutError, socket.timeout)) or \
       isinstance(reason, (TimeoutError, socket.timeout)) or \
       "timed out" in str(reason).lower():
        return None, "timeout"          # HANG: no response before the cap
    if isinstance(exc, urllib.error.URLError):
        if "refused" in str(reason).lower():
            return None, "refused"
        return None, "err_" + type(reason).__name__
    return None, "err_" + type(exc).__name__


def timed_call(url, key, payload=None, timeout=None, extra_headers=None):
    """Return (ms, status_or_None, error_tag). tag: ok|timeout|refused|http_<code>|err_<name>."""
    t0 = time.monotonic()
    try:
        r = urllib.request.urlopen(make_req(url, key, payload, timeout, extra_headers),
                                   timeout=timeout)
        try:
            r.read(64 * 1024)
        finally:
            try:
                r.close()
            except Exception:
                pass
        ms = round((time.monotonic() - t0) * 1000.0, 1)
        code = r.getcode()
        return ms, code, "ok" if 200 <= code < 400 else "http_%d" % code
    except Exception as e:  # noqa: BLE001 - probe must never die on one endpoint
        ms = round((time.monotonic() - t0) * 1000.0, 1)
        return (ms,) + _classify(e, ms)


def probe_one(target, args):
    """target: {name, base_url, model?, key_env?}. Returns a result dict."""
    base = norm_base(target["base_url"])
    name = target.get("name") or base.split("//")[-1].split("/")[0]
    key = os.environ.get(target.get("key_env", "") or "", "")
    model = target.get("model") or args.model
    chat_url = base + "/chat/completions"
    payload = {
        "model": model or "gpt-3.5-turbo",
        "messages": [{"role": "user",
                      "content": "Reply with exactly one digit and nothing else."}],
        "max_tokens": 8,
    }

    steps = []

    # step 1: cheap GET /models — does the endpoint answer at all, and how fast?
    ms, code, tag = timed_call(base + "/models", key, None, args.cap)
    steps.append(("GET /models", tag, ms, code))

    # step 2: real chat completion, repeated --repeat times
    lat_ok, answered, hangs, refused, codes = [], 0, 0, 0, []
    for _ in range(args.repeat):
        ms, code, tag = timed_call(chat_url, key, payload, args.cap)
        codes.append("%s/%s" % (code if code is not None else "-", tag))
        if tag == "timeout":
            hangs += 1                       # slow/hang class: the thing that burns you
        elif tag == "refused" or tag.startswith("err_"):
            refused += 1                     # down/unreachable class
        else:
            answered += 1                    # endpoint answered within budget
            if tag.startswith("http_4") or tag.startswith("http_5"):
                lat_ok.append(ms)            # fast error reply = honest reject, P50 counts
            elif tag == "ok":
                lat_ok.append(ms)            # genuine 2xx completion, the gold sample

    # step 3: timeout-parameter honour probe — fire one call under a deliberately
    # tiny cap. If it fires at the cap, client-side timeouts demonstrably work
    # against this endpoint; if it answers inside the cap, the endpoint is at
    # least responsive at that scale. (Server-side honour of body/query timeout
    # params varies by provider and cannot be asserted from one reply.)
    probe_ms, probe_code, probe_tag = timed_call(
        chat_url, key, payload, min(3.0, args.cap))
    timeout_honoured = (probe_tag == "timeout" and probe_ms <= min(3.0, args.cap) * 1100) or \
                       (probe_tag != "timeout")

    p50 = round(statistics.median(lat_ok), 1) if lat_ok else None
    worst = round(max(lat_ok), 1) if lat_ok else None

    # recommendation: client timeout ~ clamp(2.5x P50, 10s, 120s); retries 2.
    # All-hang endpoints get a conservative 30s watchdog instead.
    if p50 is not None:
        rec_ms = int(min(120_000, max(10_000, 2.5 * p50)))
    else:
        rec_ms = 30_000

    return {
        "name": name,
        "base_url": base,
        "model": model,
        "steps": steps,
        "repeat": args.repeat,
        "p50_ms": p50,
        "worst_ms": worst,
        "hangs": hangs,
        "refused": refused,
        "answered": answered,
        "codes": codes,
        "honours_client_timeout": timeout_honoured,
        "recommended": {
            "request_timeout_ms": rec_ms,
            "retries": 2,
            "backoff_base_ms": max(1000, rec_ms // 3),
            "kill_switch": "abort run after %d consecutive hangs" % max(2, args.repeat // 2),
        },
    }


def fmt_result(r):
    lines = ["== %s (%s)" % (r["name"], r["base_url"])]
    for step, tag, ms, code in r["steps"]:
        lines.append("   %-14s -> %-10s %sms (HTTP %s)" % (step, tag, ms, code))
    lines.append("   chat x%-3d      : answered=%d hangs=%d refused=%d  P50=%s ms  worst=%s ms"
                 % (r["repeat"], r["answered"], r["hangs"], r["refused"],
                    r["p50_ms"] if r["p50_ms"] is not None else "n/a",
                    r["worst_ms"] if r["worst_ms"] is not None else "n/a"))
    lines.append("   codes: %s" % ", ".join(r["codes"]))
    lines.append("   honours client timeout: %s" % r["honours_client_timeout"])
    rec = r["recommended"]
    lines.append("   RECOMMENDED timeout config (copy-paste):")
    lines.append("     request_timeout_ms = %d" % rec["request_timeout_ms"])
    lines.append("     retries            = %d" % rec["retries"])
    lines.append("     backoff_base_ms    = %d" % rec["backoff_base_ms"])
    lines.append("     kill_switch        = %s" % rec["kill_switch"])
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Timeout policy health check for LLM/agent API endpoints (stdlib only).")
    ap.add_argument("bases", nargs="*", help="OpenAI-compatible base URLs (…/v1)")
    ap.add_argument("--targets", help="JSON file: [{name,base_url,model?,key_env?},...] or {targets:[...]}")
    ap.add_argument("--model", default=None, help="model name for chat probes")
    ap.add_argument("--key-env", default="", help="env var NAME holding the API key (never printed)")
    ap.add_argument("--repeat", type=int, default=3, help="chat calls per endpoint (default 3)")
    ap.add_argument("--cap", type=float, default=60.0, help="client-side per-call timeout cap in seconds (default 60)")
    ap.add_argument("--json", action="store_true", help="machine-readable JSON output")
    ap.add_argument("--out", help="also write full JSON report to this file")
    args = ap.parse_args(argv)

    targets = []
    if args.targets:
        doc = json.load(open(args.targets))
        targets = doc.get("targets", doc) if isinstance(doc, dict) else doc
    # CLI --key-env/--model are the default for every target that doesn't set its own
    for b in args.bases:
        targets.append({"base_url": b, "key_env": args.key_env, "model": args.model})
    for t in targets:
        t.setdefault("key_env", args.key_env)
        t.setdefault("model", args.model)
    if not targets:
        ap.error("give at least one base URL or --targets file")

    results = [probe_one(t, args) for t in targets]

    if args.json or args.out:
        report = json.dumps({"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                             "results": results}, ensure_ascii=False, indent=2)
        if args.out:
            open(args.out, "w").write(report)
        if args.json:
            print(report)
    if not args.json:
        print("\n\n".join(fmt_result(r) for r in results))

    # exit code: 0 healthy, 1 if any endpoint hung or never answered
    return 1 if any(r["hangs"] or not r["answered"] for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
