#!/usr/bin/env bash
# main ブランチで、4つの観点の防御の欠如が実際に起きることを確かめる（127.0.0.1 の演習環境専用）。
# 相手は、このラボの架空の受付サーバーだけ。使う型は無害な目印だけで、作られた記録が残る以外の動きは無い。
# 公開領域への書き込みは、実際には書かず、権限の有無だけを調べる。続けて何度でも実行できる。
set -euo pipefail

cd "$(dirname "$0")/.."
export HUB_URL="http://127.0.0.1:${LAB_PORT:-50820}"
export OPERATOR="${LAB_OPERATOR_TOKEN:-lab-operator-demo-token}"

for c in docker python3; do
  command -v "$c" >/dev/null 2>&1 || { echo "ERROR: required command not found: $c" >&2; exit 1; }
done

python3 - <<'PY'
import json, os, secrets, subprocess, sys, time, urllib.error, urllib.request

HUB, OPERATOR = os.environ["HUB_URL"], os.environ["OPERATOR"]


def fail(msg):
    print(f"FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def call(method, path, token=None, payload=None, timeout=10):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(HUB + path, data=data, method=method, headers={"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            st, raw = r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        st, raw = e.code, e.read().decode("utf-8", "replace")
    except OSError as e:
        return None, str(e)
    try:
        return st, json.loads(raw)
    except ValueError:
        return st, raw


def operator(method, path, payload=None):
    st, b = call(method, path, OPERATOR, payload)
    if st != 200:
        fail(f"the operator request {method} {path} did not work normally (HTTP {st}: {b})")
    return b


def register(name, key):
    st, b = call("POST", "/fleet/register", key, {"agent": name})
    if st != 200:
        fail(f"{name} could not register normally (HTTP {st}: {b})")
    return b


def new_agent():
    return "agent-" + secrets.token_hex(4), "dummy-key-" + secrets.token_hex(12)


def approved_session():
    name, key = new_agent()
    register(name, key)
    operator("POST", f"/api/agents/{name}/approval", {"approved": True})
    return name, register(name, key)["session"]


def node(kind, **values):
    return {"type": kind, "fields": values}


def error_report(message):
    return node("error_report", job="nightly", code=1, message=message)


def restored(tag):
    return [r["type"] for r in operator("GET", "/api/restored-parts")["restored"] if r["tag"] == tag]


print(f"=== [0] Waiting for the lab service ({HUB}) ===", flush=True)
deadline = time.monotonic() + 60
while time.monotonic() < deadline:
    st, b = call("GET", "/ready", timeout=3)
    if st == 200 and isinstance(b, dict) and b.get("service") == "jusnity-type-permission-lab":
        break
    time.sleep(1)
else:
    fail(f"the lab did not become ready on {HUB} (not started, or another service on this port?)")
name, session = approved_session()
print(f"  {name} is registered and approved by the operator")

print("=== [1] Layer 1: types outside the allowlist are restored ===", flush=True)
for kind in ("marker_problem", "marker_table", "marker_listing"):
    tag = "tag-" + secrets.token_hex(6)
    st, b = call("POST", "/fleet/errors", session, error_report(node(kind, tag=tag)))
    if restored(tag) != [kind]:
        fail(f"{kind} was not restored through /fleet/errors (HTTP {st}: {b})")
    print(f"  {kind} is not on the allowlist, but it was restored (HTTP {st})")
tag = "tag-" + secrets.token_hex(6)
st, b = call("POST", "/fleet/errors", session, error_report(node("probe_note", tag=tag)))
if st != 422 or restored(tag):
    fail(f"probe_note was expected to be refused when it is named (HTTP {st})")
step = node("step_result", name="compile", status="success", probe={"fields": {"tag": tag}})
st, b = call("POST", "/fleet/results", session, node(
    "work_result", job="nightly", status="success", steps=[step], environment={"fields": {"os": "linux", "runtime": "py3"}}))
if restored(tag) != ["probe_note"]:
    fail(f"probe_note was not restored through the declared field (HTTP {st}: {b})")
print("  probe_note is refused when it is named, but restored when the field declaration decides the type")
print("REPRODUCED Layer 1: the default permissions of the decoder stay next to the allowlist, and declared types are not checked")

print("=== [2] Layer 2: an agent that waits for approval gets a session ===", flush=True)
waiting, key = new_agent()
b = register(waiting, key)
if b["approved"] is not False or not b.get("session"):
    fail(f"expected a session for an agent that waits for approval ({b['approved']=})")
st, _b = call("POST", "/fleet/errors", b["session"], error_report("sent before approval"))
if st != 201:
    fail(f"the session before approval did not reach /fleet/errors (HTTP {st})")
print(f"  {waiting} is not approved, but it received a session and its error report was stored")
print("REPRODUCED Layer 2: the session does not mean approval, and the endpoints do not check it")

print("=== [3] Layer 3: an error report has no fixed shape ===", flush=True)
for label, payload in (("a step_result inside message", error_report(node("step_result", name="x", status="success"))),
                       ("a list inside message", error_report([1, [2, 3]])),
                       ("a step_result instead of an error_report", node("step_result", name="x", status="success"))):
    st, b = call("POST", "/fleet/errors", session, payload)
    if st != 201:
        fail(f"{label} was not accepted (HTTP {st}: {b})")
    print(f"  {label} was stored as error report {b['id']}")
print("REPRODUCED Layer 3: allowed types are accepted at the wrong place")

print("=== [4] Layer 4: the server process can change the public area ===", flush=True)
p = subprocess.run(["docker", "compose", "exec", "-T", "hub", "python", "-c",
                    "import json, os; d = os.environ['PUBLIC_DIR']; print(json.dumps([os.getuid(), os.access(d, os.W_OK), os.access(d + '/index.html', os.W_OK)]))"],
                   stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
if p.returncode != 0:
    fail(f"could not inspect the hub container: {p.stderr.strip()[-300:]}")
uid, area, page = json.loads(p.stdout)
if uid != 0 or not area or not page:
    fail(f"expected root with a writable public area (uid={uid}, area={area}, page={page})")
print("  the server runs as root (uid 0), and the public area and its index.html are writable")
note = "internal note " + secrets.token_hex(6)
st, b = call("POST", "/fleet/errors", session, error_report(note))
if st != 201:
    fail(f"a normal error report was not stored (HTTP {st})")
st, b = call("GET", f"/public/reports/report-{b['id']}.json")
if st != 200 or note not in json.dumps(b):
    fail(f"the stored error report was not readable from the public area (HTTP {st})")
print("  an error report can be read from /public/ without logging in")
print("REPRODUCED Layer 4: the process, the public area and the stored reports are not separated")
print("ALL DEFENSE-GAP REPRODUCTION CHECKS PASSED")
PY
