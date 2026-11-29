#!/usr/bin/env bash
#
# Intake: a pasted list, proposed, then committed.
#
#   docker compose up -d && ./scripts/e2e-intake.sh
#
# What is being proved:
#
#   * proposing writes nothing;
#   * a line that is already a task is found, across organisations, and the
#     line goes where that task is;
#   * nothing is proposed or done outside what the caller could do anyway —
#     a project they can only read, a task they can't see;
#   * committing does each row on its own: one refused row costs nobody the
#     rest;
#   * every committed line pointing at a task is counted, and from the second
#     earlier mention the proposal says so (`nag`).
#
# Works with or without LLM_URL set — it asserts only what holds either way.
#
# Creates real accounts and leaves them behind. Dev stacks only.
set -u
B=http://localhost
S=$(date +%s)
pass=0; fail=0
ok(){ if [ "$2" = "$3" ]; then echo "  ok   $1"; pass=$((pass+1)); else echo "  FAIL $1: expected [$3] got [$2]"; fail=$((fail+1)); fi; }

signup(){ curl -s -c "$1" -o /dev/null -H 'Content-Type: application/json' -H 'rid: emailpassword' \
  -H 'st-auth-mode: cookie' -X POST $B/api/auth/signup \
  -d "{\"formFields\":[{\"id\":\"email\",\"value\":\"$2\"},{\"id\":\"password\",\"value\":\"Testpass123\"}]}"; }
code(){ curl -s -o /dev/null -w '%{http_code}' "$@"; }
j(){ python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }
post(){ curl -s -b "$1" -H 'Content-Type: application/json' -X POST "$2" -d "$3"; }
jsonstr(){ python3 -c "import json,sys; print(json.dumps(sys.argv[1]))" "$1"; }

A=ina$S@example.com; O=ino$S@example.com
signup /tmp/ina.jar $A; signup /tmp/ino.jar $O
curl -s -o /dev/null -b /tmp/ina.jar $B/api/me; curl -s -o /dev/null -b /tmp/ino.jar $B/api/me

# Alice owns two organisations. Olga owns a third that Alice is a member of,
# with one project Alice can only read and one task Alice can't see.
ORG1=$(post /tmp/ina.jar $B/api/organisations "{\"name\":\"Boatyard $S\"}" | j "d['id']")
ORG2=$(post /tmp/ina.jar $B/api/organisations "{\"name\":\"Bakery $S\"}" | j "d['id']")
ORG3=$(post /tmp/ino.jar $B/api/organisations "{\"name\":\"Olga's $S\"}" | j "d['id']")
T=$(post /tmp/ino.jar $B/api/organisations/$ORG3/invites "{\"email\":\"$A\",\"role\":\"member\"}" | j "d['invite_url'].rsplit('/',1)[1]")
curl -s -o /dev/null -b /tmp/ina.jar -X POST $B/api/invites/$T/accept

ok "an admin can describe an organisation" \
  "$(curl -s -b /tmp/ina.jar -X PATCH -H 'Content-Type: application/json' $B/api/organisations/$ORG2 \
     -d '{"description":"Bread, cakes, the ovens and the shop."}' | j "d['description']")" \
  "Bread, cakes, the ovens and the shop."
ok "a member can't" \
  "$(code -b /tmp/ina.jar -X PATCH -H 'Content-Type: application/json' $B/api/organisations/$ORG3 -d '{"description":"mine now"}')" \
  "403"
ok "renaming alone still works" \
  "$(curl -s -b /tmp/ina.jar -X PATCH -H 'Content-Type: application/json' $B/api/organisations/$ORG2 \
     -d "{\"name\":\"Bakery $S\"}" | j "d['description'] is not None")" "True"

P1=$(post /tmp/ina.jar $B/api/organisations/$ORG1/projects "{\"name\":\"Hull $S\"}" | j "d['id']")
P3=$(post /tmp/ino.jar $B/api/organisations/$ORG3/projects "{\"name\":\"Readonly $S\"}" | j "d['id']")
AID=$(curl -s -b /tmp/ina.jar $B/api/me | j "d['id']")
post /tmp/ino.jar $B/api/organisations/$ORG3/projects/$P3/access "{\"user_id\":\"$AID\",\"level\":\"read\"}" >/dev/null
TASK1=$(post /tmp/ina.jar $B/api/organisations/$ORG2/tasks "{\"title\":\"Replace the thermostat on oven two $S\"}" | j "d['id']")
SECRET=$(post /tmp/ino.jar $B/api/organisations/$ORG3/tasks "{\"title\":\"Olga's private plan for the thermostat $S\"}" | j "d['id']")

TEXT="Replace the thermostat on oven two $S
- Sand and varnish the keel $S — before the spring launch
    check the tide tables too
Order flour for the weekend $S"
BODY="{\"text\":$(jsonstr "$TEXT"),\"organisation_id\":\"$ORG1\"}"

echo "== proposing writes nothing, and reads the paste"
BEFORE=$(curl -s -b /tmp/ina.jar "$B/api/organisations/$ORG1/tasks?limit=1" -D - -o /dev/null | grep -i x-total-count | tr -dc 0-9)
PROP=$(post /tmp/ina.jar $B/api/intake/propose "$BODY")
AFTER=$(curl -s -b /tmp/ina.jar "$B/api/organisations/$ORG1/tasks?limit=1" -D - -o /dev/null | grep -i x-total-count | tr -dc 0-9)
ok "no task appeared"               "$AFTER" "$BEFORE"
ok "three items"                    "$(echo "$PROP" | j "len(d['items'])")" "3"
ok "title and detail split on the dash" \
  "$(echo "$PROP" | j "d['items'][1]['description'].split(chr(10))[0]")" "before the spring launch"
ok "the indented line is detail too" \
  "$(echo "$PROP" | j "d['items'][1]['description'].split(chr(10))[1]")" "check the tide tables too"

echo "== an existing task is found, and the line goes where it is"
ok "matched to the existing task"   "$(echo "$PROP" | j "d['items'][0]['match_task_id']")" "$TASK1"
ok "in that task's organisation"    "$(echo "$PROP" | j "d['items'][0]['organisation_id']")" "$ORG2"
ok "never mentioned before"         "$(echo "$PROP" | j "d['items'][0]['times_mentioned']")" "0"
ok "a task Alice can't see is never a candidate" \
  "$(echo "$PROP" | j "sum(c['task_id']=='$SECRET' for i in d['items'] for c in i['candidates'])")" "0"

echo "== what is offered is what the caller could do"
ok "all three organisations"        "$(echo "$PROP" | j "len(d['organisations'])")" "3"
ok "a read-only project isn't offered" \
  "$(echo "$PROP" | j "sum(p['id']=='$P3' for o in d['organisations'] for p in o['projects'])")" "0"
ok "her own project is"             \
  "$(echo "$PROP" | j "sum(p['id']=='$P1' for o in d['organisations'] for p in o['projects'])")" "1"
ok "the description travels"        \
  "$(echo "$PROP" | j "[o['description'] for o in d['organisations'] if o['id']=='$ORG2'][0]")" \
  "Bread, cakes, the ovens and the shop."

echo "== committing: each row on its own"
ROWS="[
 {\"action\":\"comment\",\"organisation_id\":\"$ORG2\",\"task_id\":\"$TASK1\",\"line\":\"Replace the thermostat on oven two $S\"},
 {\"action\":\"create\",\"organisation_id\":\"$ORG1\",\"project_id\":\"$P1\",\"title\":\"Sand and varnish the keel $S\",\"description\":\"- before the spring launch\",\"priority\":\"high\",\"line\":\"Sand and varnish the keel\"},
 {\"action\":\"create\",\"organisation_id\":\"$ORG3\",\"project_id\":\"$P3\",\"title\":\"Sneak into the read-only project $S\",\"line\":\"x\"},
 {\"action\":\"comment\",\"organisation_id\":\"$ORG3\",\"task_id\":\"$SECRET\",\"line\":\"poke Olga's task\"},
 {\"action\":\"create\",\"organisation_id\":\"$ORG2\",\"title\":\"Order flour for the weekend $S\",\"line\":\"Order flour\"}
]"
OUT=$(post /tmp/ina.jar $B/api/intake/commit "{\"rows\":$ROWS}")
ok "the comment worked"             "$(echo "$OUT" | j "d[0]['ok']")" "True"
ok "the new task worked"            "$(echo "$OUT" | j "d[1]['ok']")" "True"
ok "a read-only project is refused" "$(echo "$OUT" | j "d[2]['ok'], d[2]['error']")" "False you have read-only access to that project"
ok "an invisible task is not found" "$(echo "$OUT" | j "d[3]['ok'], d[3]['error']")" "False task not found"
ok "and the row after them still ran" "$(echo "$OUT" | j "d[4]['ok']")" "True"
NEW=$(echo "$OUT" | j "d[1]['task_id']")
ok "the task is in the project, at the priority" \
  "$(curl -s -b /tmp/ina.jar $B/api/organisations/$ORG1/tasks/$NEW | j "d['project_id'], d['priority']")" "$P1 high"
ok "its description became a list" \
  "$(curl -s -b /tmp/ina.jar $B/api/organisations/$ORG1/tasks/$NEW | j "'<li>' in d['description']")" "True"
ok "the comment quotes the line" \
  "$(curl -s -b /tmp/ina.jar $B/api/organisations/$ORG2/tasks/$TASK1/comments | j "'oven two' in d['messages'][-1]['body']")" "True"
ok "olga's task got nothing" \
  "$(curl -s -b /tmp/ino.jar $B/api/organisations/$ORG3/tasks/$SECRET/comments | j "len(d['messages'])")" "0"

echo "== bringing it up again, and again"
P2=$(post /tmp/ina.jar $B/api/intake/propose "$BODY")
ok "one earlier mention, no nag yet" "$(echo "$P2" | j "d['items'][0]['times_mentioned'], d['items'][0]['nag']")" "1 False"
ok "the new task is now the match for its line" \
  "$(echo "$P2" | j "d['items'][1]['match_task_id']")" "$NEW"
post /tmp/ina.jar $B/api/intake/commit \
  "{\"rows\":[{\"action\":\"mention\",\"organisation_id\":\"$ORG2\",\"task_id\":\"$TASK1\",\"line\":\"oven two again\"}]}" >/dev/null
ok "'just note it' leaves no comment" \
  "$(curl -s -b /tmp/ina.jar $B/api/organisations/$ORG2/tasks/$TASK1/comments | j "len(d['messages'])")" "1"
P3OUT=$(post /tmp/ina.jar $B/api/intake/propose "$BODY")
ok "two earlier mentions: nag"      "$(echo "$P3OUT" | j "d['items'][0]['times_mentioned'], d['items'][0]['nag']")" "2 True"
ok "olga never sees alice's count" \
  "$(post /tmp/ino.jar $B/api/intake/propose "$BODY" | j "max([c['times_mentioned'] for i in d['items'] for c in i['candidates']] or [0])")" "0"

echo "== over MCP: the same two halves, as the token's owner"
rpc(){ # $1 token  $2 method  $3 params-json — payload built by python, see e2e-mcp.sh
  python3 -c "import json,sys; print(json.dumps({'jsonrpc':'2.0','id':1,'method':sys.argv[1],'params':json.loads(sys.argv[2])}))" "$2" "$3" > /tmp/in-mcp-req.json
  curl -s -X POST $B/mcp -H "Authorization: Bearer $1" -H 'Content-Type: application/json' \
    -H 'Accept: application/json, text/event-stream' -H 'MCP-Protocol-Version: 2025-06-18' \
    --data-binary @/tmp/in-mcp-req.json
}
tool(){ # $1 token  $2 tool-name  $3 arguments-json; via a file, for bash 3.2's sake
  python3 -c "import json,sys; print(json.dumps({'name':sys.argv[1],'arguments':json.loads(sys.argv[2])}))" "$2" "$3" > /tmp/in-mcp-args.json
  rpc "$1" tools/call "$(cat /tmp/in-mcp-args.json)"
}
mtext(){ python3 -c "
import json,sys
raw=sys.stdin.read()
for line in raw.splitlines():
    if line.startswith('data:'): raw=line[5:]
print(json.loads(raw)['result']['content'][0]['text'])"; }
TOK=$(post /tmp/ina.jar $B/api/me/tokens '{"name":"Intake test","scope":"write"}' | j "d['token']")
RTOK=$(post /tmp/ina.jar $B/api/me/tokens '{"name":"Intake read","scope":"read"}' | j "d['token']")
PARGS=$(python3 -c "import json,sys; print(json.dumps({'text':sys.argv[1]}))" "Replace the thermostat on oven two $S")
MP=$(tool $TOK intake_propose "$PARGS" | mtext)
ok "intake_propose finds the existing task" "$(echo "$MP" | grep -c "already a task: \[$TASK1\]")" "1"
ok "and says to look at it"           "$(echo "$MP" | grep -c "LOOK AT IT")" "1"
ok "a read token may propose"         "$(tool $RTOK intake_propose "$PARGS" | mtext | grep -c "already a task")" "1"
CARGS=$(python3 -c "import json,sys; print(json.dumps({'rows':[{'action':'comment','organisation_id':sys.argv[1],'task_id':sys.argv[2],'line':'oven two, from the assistant'},{'action':'create','organisation_id':sys.argv[3],'project_id':sys.argv[4],'title':'not allowed','line':'x'}]}))" "$ORG2" "$TASK1" "$ORG3" "$P3")
MC=$(tool $TOK intake_commit "$CARGS" | mtext)
ok "intake_commit does the row it may"  "$(echo "$MC" | grep -c "^0. Commented on \[$TASK1\]")" "1"
ok "and says why it didn't do the other" "$(echo "$MC" | grep -c "^1. Not done: you have read-only access to that project")" "1"
ok "the comment carries the token's name" \
  "$(curl -s -b /tmp/ina.jar $B/api/organisations/$ORG2/tasks/$TASK1/comments | j "d['messages'][-1]['via']")" "Intake test"
ok "a read token may not commit" \
  "$(tool $RTOK intake_commit "$CARGS" | grep -c "read-only")" "1"

echo "== your own rules: organisations left out, instructions kept"
putrules(){ curl -s -b /tmp/ina.jar -H 'Content-Type: application/json' -X PUT $B/api/intake/rules -d "$1"; }
R=$(putrules "{\"instructions\":\"Invoices go to the Bakery.\",\"ignored_organisation_ids\":[\"$ORG3\",\"$(python3 -c 'import uuid;print(uuid.uuid4())')\"]}")
ok "the instructions are kept"      "$(echo "$R" | j "d['instructions']")" "Invoices go to the Bakery."
ok "olga's is switched off"         "$(echo "$R" | j "[o['ignored'] for o in d['organisations'] if o['id']=='$ORG3'][0]")" "True"
ok "an id she isn't in changes nothing" "$(echo "$R" | j "len(d['organisations'])")" "3"
P4=$(post /tmp/ina.jar $B/api/intake/propose "$BODY")
ok "a switched-off organisation isn't offered" \
  "$(echo "$P4" | j "sum(o['id']=='$ORG3' for o in d['organisations'])")" "0"
ok "nor searched for matches" \
  "$(echo "$P4" | j "sum(c['organisation_id']=='$ORG3' for i in d['items'] for c in i['candidates'])")" "0"
ok "olga's own rules are her own" \
  "$(curl -s -b /tmp/ino.jar $B/api/intake/rules | j "d['instructions']")" ""
putrules "{\"instructions\":\"\",\"ignored_organisation_ids\":[\"$ORG1\",\"$ORG2\",\"$ORG3\"]}" >/dev/null
ok "everything switched off says how to fix it" \
  "$(post /tmp/ina.jar $B/api/intake/propose "$BODY" | j "'under Rules' in d['detail']")" "True"
R=$(putrules '{"instructions":"","ignored_organisation_ids":[]}')
ok "and back on"                    "$(echo "$R" | j "sum(o['ignored'] for o in d['organisations']), d['instructions']")" "0 "
ok "rules past the limit are 422" \
  "$(code -b /tmp/ina.jar -H 'Content-Type: application/json' -X PUT $B/api/intake/rules -d "{\"instructions\":\"$(python3 -c 'print("x"*4001)')\"}")" "422"

echo "== refusals"
ok "empty text is 422"              "$(code -b /tmp/ina.jar -X POST -H 'Content-Type: application/json' $B/api/intake/propose -d '{"text":"  \n "}')" "422"
ok "an unknown action is 422"       "$(code -b /tmp/ina.jar -X POST -H 'Content-Type: application/json' $B/api/intake/commit -d "{\"rows\":[{\"action\":\"delete\",\"organisation_id\":\"$ORG1\"}]}")" "422"
ok "signed out is 401"              "$(code -X POST -H 'Content-Type: application/json' $B/api/intake/propose -d '{"text":"x"}')" "401"

echo
echo "passed $pass, failed $fail"
[ "$fail" -eq 0 ]
