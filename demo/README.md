# demo — real runs

`local-endpoint-run.txt` / `local-endpoint-report.json` — probe against a real (private, local)
OpenAI-compatible inference endpoint, 5 real chat completions inside an already-paid local
subscription, `--repeat 5 --cap 45`. Result: 5/200 OK, P50≈328ms, worst≈8214ms, hangs=0,
recommended `request_timeout_ms=10000`.

`hang-endpoint-run.txt` — a local socket server that accepts TCP connections but never replies
(simulating the classic provider hang), probed with `--cap 3`. Result: both calls fire the client
timeout at ~3.0s, `hangs=2`, exit code 1.

The endpoint host is private (LAN IP); no keys or identifiers are leaked — keys were passed via
`--key-env` and are never printed by the tool.
