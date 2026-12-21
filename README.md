# timeout-probe-kit

**Who it's for:** developers and small teams who write automation on top of AI agent / LLM APIs.
**What it solves:** one provider call hangs for 30 minutes, your script is dead in the water, and you
still don't know *which* endpoint is slow. `probe.py` fires real calls at each endpoint you give it
and reports **P50 latency, hang count, refused count, and whether your client-side timeout is
actually honoured** — then prints a ready-to-paste recommended timeout config.
**License line:** open-source beta free; hosted version in preparation (continuous provider
latency baselines).

Zero dependencies — Python 3.8+ standard library only (`urllib`). No pip, no venv, one file.

## One command

```bash
python3 probe.py https://api.example.com/v1 \
    --model some-model --key-env SOME_API_KEY --repeat 5
```

Keys are read from an **env-var name** (`--key-env`), never from the command line, and never
printed — safe to paste your shell history into a bug report.

Multiple endpoints at once, with per-target config:

```bash
python3 probe.py --targets targets.json --json > report.json
```

```json
[
  {"name": "provider-a", "base_url": "https://a.example/v1", "model": "a-chat", "key_env": "A_KEY"},
  {"name": "provider-b", "base_url": "https://b.example/v1", "model": "b-chat", "key_env": "B_KEY"}
]
```

## What you get

```
== 192.168.254.127:8080 (http://192.168.254.127:8080/v1)
   GET /models    -> ok         16.1ms (HTTP 200)
   chat x5        : answered=5 hangs=0 refused=0  P50=328.3 ms  worst=8214.2 ms
   codes: 200/ok, 200/ok, 200/ok, 200/ok, 200/ok
   honours client timeout: True
   RECOMMENDED timeout config (copy-paste):
     request_timeout_ms = 10000
     retries            = 2
     backoff_base_ms    = 3333
     kill_switch        = abort run after 2 consecutive hangs
```

A hanging endpoint (TCP accepts, never replies) is caught by the client cap and reported as
`hangs`:

```
== 127.0.0.1:59997 (http://127.0.0.1:59997/v1)
   GET /models    -> timeout    3007.5ms (HTTP None)
   chat x2        : answered=0 hangs=2 refused=0  P50=n/a ms  worst=n/a ms
   codes: -/timeout, -/timeout
```

Exit code is `0` when every endpoint answered within budget, `1` if any endpoint hung or never
answered — so you can wire it straight into CI.

## How to read the report

| Field | Meaning |
|---|---|
| `P50` / `worst` | Real chat-completion latency across `--repeat` calls (fast 4xx/5xx rejects count as answered) |
| `hangs` | Calls that hit your `--cap` with no response — the calls that silently eat your run |
| `refused` | Connection refused / unreachable — endpoint down class |
| `honours client timeout` | Whether a deliberately-tiny client cap fires correctly against this endpoint |
| `request_timeout_ms` | `clamp(2.5 × P50, 10000ms, 120000ms)` — paste into your HTTP client config |

Full demo runs (real local endpoint + simulated hang) live in [`demo/`](demo/).

## Why

Most agent-pipeline outages are not crashes — they are calls that simply never return. Every SDK
has different timeout defaults (or none), and provider latency shifts week to week. Before you
pick a timeout number for production, measure it: one probe run gives you the honest P50, the hang
rate, and a number you can defend in code review.

## Status & feedback

Open-source beta, free during the beta; a hosted version (continuous provider latency baselines)
is in preparation. Open an issue or PR — cross-provider P50/hang tables from real runs are
especially welcome.
