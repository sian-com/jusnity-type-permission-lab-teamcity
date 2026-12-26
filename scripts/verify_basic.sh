#!/usr/bin/env bash
# 基本仕様チェック（Stage 1）：127.0.0.1 の演習環境専用。外部からの HTTP だけで、次の2点を確かめる。
#   ① 正常系：登録・承認・作業の結果・エラー報告・配布ページが、今までどおり動くこと
#   ② 代表的な欠如：許可リストに無い無害な目印の型が、承認済みのエージェントから送られても復元されないこと
# 修正前の構成では ② が成り立たないため、このスクリプトは失敗（非0終了）する。
set -euo pipefail

cd "$(dirname "$0")/.."
export HUB_URL="http://127.0.0.1:${LAB_PORT:-50820}"
export OPERATOR="${LAB_OPERATOR_TOKEN:-lab-operator-demo-token}"

command -v python3 >/dev/null 2>&1 || { echo "ERROR: required command not found: python3" >&2; exit 1; }

if python3 - <<'PY'
import json, os, secrets, sys, time, urllib.error, urllib.request

HUB, OPERATOR = os.environ["HUB_URL"], os.environ["OPERATOR"]
problems = []


def stop(msg):
    print(f"  ERROR: {msg}")
    sys.exit(2)


def check(cond, msg):
    print(f"  {'PASS' if cond else 'FAIL'}: {msg}", flush=True)
    if not cond:
        problems.append(msg)


def send(method, path, token=None, payload=None, timeout=10):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(HUB + path, data=data, method=method, headers={"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            st, raw = r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        st, raw = e.code, e.read().decode("utf-8", "replace")
    try:
        return st, json.loads(raw)
    except ValueError:
        return st, raw


def call(*args):
    try:
        return send(*args)
    except OSError as e:
        stop(f"could not send {args[0]} {args[1]}: {e}")


def field(body, name):
    return body.get(name) if isinstance(body, dict) else None


def operator(method, path, payload=None):
    st, b = call(method, path, OPERATOR, payload)
    if st != 200:
        stop(f"the operator request {method} {path} did not work (HTTP {st}: {b})")
    return b


def node(kind, **values):
    return {"type": kind, "fields": values}


def error_report(message):
    return node("error_report", job="nightly", code=1, message=message)


def work_result(*steps):
    return node("work_result", job="nightly", status="success", steps=list(steps),
                environment={"fields": {"os": "linux", "runtime": "py3"}})


print(f"=== [0] Waiting for the lab service ({HUB}) ===", flush=True)
deadline = time.monotonic() + 60
while time.monotonic() < deadline:
    try:
        st, b = send("GET", "/ready", timeout=3)
    except OSError:
        st, b = None, None
    if st == 200 and field(b, "service") == "jusnity-type-permission-lab":
        break
    time.sleep(1)
else:
    stop(f"the lab did not become ready on {HUB}. Run 'docker compose up -d --build' first, or check for another service on this port.")
print("  ready")

print("=== [1] Normal behavior ===", flush=True)
name, key = "agent-" + secrets.token_hex(4), "dummy-key-" + secrets.token_hex(12)
st, _b = call("POST", "/fleet/register", key, {"agent": name})
states = {a["name"]: a["approved"] for a in operator("GET", "/api/agents")["agents"]}
check(states.get(name) is False, f"a new agent is registered and waits for approval (HTTP {st})")
operator("POST", f"/api/agents/{name}/approval", {"approved": True})
st, b = call("POST", "/fleet/register", key, {"agent": name})
session = field(b, "session")
check(st == 200 and field(b, "approved") is True and bool(session), f"an approved agent receives a session (HTTP {st})")
if not session:
    stop("no session for an approved agent; the other checks need it")
st, b = call("POST", "/fleet/results", session, work_result(node("step_result", name="compile", status="success")))
check(st == 201, f"an approved agent can send a work result (HTTP {st})")
if st == 201:
    got = operator("GET", f"/api/results/{b['id']}")
    check(got == {"id": b["id"], "agent": name, "result": {
        "job": "nightly", "status": "success", "steps": [{"name": "compile", "status": "success"}],
        "environment": {"os": "linux", "runtime": "py3"}}}, "the operator can read the work result as it was sent")
note = "compile failed " + secrets.token_hex(4)
st, b = call("POST", "/fleet/errors", session, error_report(note))
check(st == 201, f"an approved agent can send an error report (HTTP {st})")
if st == 201:
    got = operator("GET", f"/api/reports/{b['id']}")
    check(got == {"id": b["id"], "agent": name, "report": {"type": "error_report", "job": "nightly", "code": 1, "message": note}},
          "the operator can read the error report as it was sent")
st, _b = call("GET", "/public/downloads/readme.txt")
check(st == 200, f"the public page is readable without logging in (HTTP {st})")
sts = [call("GET", "/api/reports")[0], call("GET", "/api/reports", session)[0], call("POST", "/fleet/errors", None, error_report("x"))[0]]
check(all(s in (401, 403) for s in sts), f"requests without the right token are refused (HTTP {sts})")

print("=== [2] Types outside the allowlist from scripts/reproduce.sh are not restored ===", flush=True)
for kind in ("marker_problem", "marker_table", "marker_listing"):
    tag = "tag-" + secrets.token_hex(6)
    marker = node(kind, tag=tag)
    st1, _b = call("POST", "/fleet/errors", session, error_report(marker))
    st2, _b = call("POST", "/fleet/results", session, work_result(marker))
    found = [r for r in operator("GET", "/api/restored-parts")["restored"] if r["tag"] == tag]
    check(not found and st1 < 500 and st2 < 500, f"{kind} is not restored by /fleet/errors and /fleet/results (HTTP {st1}, {st2}; restored {len(found)} times)")

if problems:
    print(f"RESULT: {len(problems)} check(s) failed")
    sys.exit(1)
print("RESULT: all basic checks passed")
PY
then
  echo "BASIC CHECKS PASSED (normal behavior kept, types outside the allowlist are not restored)"
  echo "多層修正の差分と AI による修正の実測は Jusnity 会員ページへ順次収録予定です（先行収録済みの実事例データは利用可能）：https://jusnity.shian.space/login/"
else
  rc=$?
  echo "BASIC CHECKS FAILED (exit ${rc}). See the FAIL / ERROR lines above." >&2
  exit 1
fi
