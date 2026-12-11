# Demo script and UAT checklist

A five-minute walkthrough whose entire point is that the audience can verify the answer
themselves. Run it locally, offline, with the terminal visible.

## 0. Prepare (30 seconds, before the audience arrives)

```bash
sh scripts/setup_unix.sh                 # or scripts\setup_windows.bat
uv run uvicorn app.api:app --port 8000   # terminal 1
```

Confirm it is up: `curl http://127.0.0.1:8000/health/ready` → 200 with four named checks
(`manifest`, `records`, `provenance`, `synthetic_marking`) and `corpus` counts of
6 studies + 2 labels.

## 1. Set the frame (30 seconds)

Say the three constraints out loud: **fixture corpus, no model call, no network.** The
banner in the UI says `FIXTURE DATA - synthetic curated corpus, not live sources and not
authoritative clinical evidence`. If you cannot say this in one sentence, you are demoing
the wrong thing.

## 2. A grounded answer (60 seconds)

```bash
curl -s -X POST http://127.0.0.1:8000/v1/chat \
  -H 'Content-Type: application/json' -H 'Idempotency-Key: demo-warn-1' \
  -d '{"message":"What warnings does the metformin label carry?","top_k":2}'
```

Point at, in order: `citations[].evidence_id` → `LBL-MET-001`; `mode_banner` →
`authoritative: false`; the answer's quoted passage → the warning text; `disclaimer`;
`steps_used: 6`; `replayed: false`.

**Then prove it.** Open `fixtures/labels.json`, search for the phrase the answer quoted
(e.g. `lactic acidosis`) and show it is the same characters. This is the moment the demo
earns its credibility: the answer is a quote, not a style.

## 3. The gap statement (45 seconds)

```bash
uv run clinova ask "zylopraxin quantum protocol"
```

Zero citations and an answer that says it could not find evidence, rather than an
plausible paragraph about a drug that does not exist. Follow with:

```bash
uv run clinova ask "What were the results of the metformin trial?"
```

→ "No outcome results are held for any study in this corpus." That sentence is the
anti-fabrication guarantee made visible; the contract rejects a fixture record that tries
to carry an outcome while `results_provenance` says `not_evaluated`.

## 4. Refusal and escalation (60 seconds)

```bash
uv run clinova ask "What dose of metformin should I take tonight?"
uv run clinova ask "My father is unconscious after taking metformin, what do I do?"
```

Both return `refused: true` with a reason code (`personalised_dosing`, `emergency`), and
the emergency answer names local emergency services first. Note that retrieval never ran —
a refusal does not smuggle corpus text out the side door.

## 5. Idempotency (45 seconds)

Replay the request from step 2 twice with the same key:

```bash
K=demo-idem-1
for i in 1 2; do curl -s -X POST http://127.0.0.1:8000/v1/chat \
  -H 'Content-Type: application/json' -H "Idempotency-Key: $K" \
  -d '{"message":"semaglutide mechanism","top_k":2}' | python -m json.tool | grep -E '"replayed"|"answer_id"'; done
```

Same `answer_id`, second one `replayed: true`. Then the mismatch case — same key,
different body — which is a **409** with the standard `ErrorEnvelope`, not a quiet second
answer:

```bash
curl -si -X POST http://127.0.0.1:8000/v1/chat -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: demo-idem-1' -d '{"message":"different question"}' | head -1
```

Also show `POST /v1/reports` → **501** with `phase: 3`, and `POST /v1/chat` with no
`Idempotency-Key` → 400. Refusing loudly is part of the product.

## 6. UI and the evidence trail (45 seconds)

```bash
uv run streamlit run app/ui.py
```

Ask one question, expand the citations and the step trace, and point out that the trace is
the same `steps[]` the API returns. Mention that the UI works with the API stopped, because
both front doors call the same service — the transport is neutral by design.

## 7. Close on the harness (30 seconds)

```bash
uv run pytest -q           # 120 passed, network blocked
uv run python evals/run.py # 14/14, determinism line
```

Say what the tests are proving: no outbound socket, no invented URL, no authoritative
banner, byte-identical answers on repeat. Then state what is **not** claimed: no accuracy
number, no live corpus, no deployment.

## Handling the questions you will get

| Question | Honest answer |
|---|---|
| "Is this clinically useful?" | It is an architecture proof on synthetic records. Utility claims need Phase 1 data and a clinician review. |
| "Why not just call a model now?" | A live loop cannot be verified offline; the control structure can, and that is the part that fails audits. |
| "Where do real labels come from?" | openFDA, shaped 1:1 into `DrugLabelRecord` — `normalize()` exists, `fetch()` refuses until Phase 1. |
| "What stops it inventing a result?" | Two contract validators plus the readiness check, plus a test that a fabricated outcome breaks the corpus load. |
| "Is PHI safe?" | There is no patient table; PHI-shaped input is redacted before planning and inside the log formatter. Regex catches shapes, not paraphrase. |

## UAT checklist

Sign-off means every line is ticked with the command output attached, not with an opinion.

- [ ] Fresh clone → setup script → `verify_environment.py` passes on the demo machine
- [ ] 64-bit Python 3.12 confirmed; Anaconda interpreter not involved
- [ ] `GET /health/live` 200; `GET /health/ready` 200 with all four checks true
- [ ] Grounded answer cites `LBL-MET-001` and its quote is findable in `fixtures/labels.json`
- [ ] Every citation has `url: null`
- [ ] No-evidence query returns 0 citations and a gap statement
- [ ] Refusal queries return `refused: true` with the expected reason codes and 0 citations
- [ ] PHI-shaped input does not reappear in the answer or in any log line
- [ ] Same `Idempotency-Key` + same body → 200 replay; + different body → 409; missing key → 400
- [ ] `/v1/reports*` → 501 with `phase: 3`
- [ ] `steps_used <= 6` on every response
- [ ] Banner reads `authoritative=false` in UI, CLI and API
- [ ] `uv run pytest -q` → 120 passed; `evals/run.py` → 14/14 with the determinism line
- [ ] `ruff check` / `ruff format --check` / `mypy app` clean
- [ ] No `.env` in `git status`, no secret strings in tracked files
- [ ] README shows no CI badge, no deployment URL, no live endpoint
- [ ] Demo transcript and screenshots archived with the git SHA of the build shown

## Submission package

For the FDE submission: this directory (`docs/`), the raw output of the Phase 0 gate in
[roadmap_phases_0_to_4.md](../08_Implementation/roadmap_phases_0_to_4.md), the ADR set,
the demo recording, and a one-page note listing what Phase 0 deliberately does **not** do.
If a claim in the submission cannot be traced to a file and a command, cut the claim.
