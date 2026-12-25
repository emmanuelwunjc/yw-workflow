#!/bin/bash
# Self-test for audit.sh, fixes.sh and cost.sh with a fake gcloud and bq on PATH. Nothing reaches Google.
# The fixtures copy the JSON shapes of real list calls on YOUR_PROJECT_ID (2026-11-24).
# Run: bash skills/gcp-cost-audit/test-audit.sh (from the yw-workflow repo root)
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fail=0
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; fail=1; fi; }

mkdir -p "$T/bin" "$T/fx"
cat >"$T/bin/gcloud" <<'EOF'
#!/bin/bash
echo "$*" >>"$FAKE_LOG"
case "$*" in
  "run services list"*) k=run-service ;; "run jobs list"*) k=run-job ;;
  "scheduler jobs list"*) k=scheduler ;; "storage buckets list"*) k=bucket ;;
  "storage objects list"*)
    k=bucket-readme
    b="${4#gs://}"; b="${b%%/*}"
    [ "$FAKE_FAIL" = "$k" ] || [ "$FAKE_FAIL" = "$k:$b" ] && { echo "ERROR: (gcloud.$k) PERMISSION_DENIED" >&2; exit 1; }
    if [ -f "$FAKE_DIR/readme-$b.json" ]; then cat "$FAKE_DIR/readme-$b.json"; else echo "[]"; fi
    exit 0 ;;
  "artifacts repositories list"*) k=repo ;; "pubsub topics list"*) k=topic ;;
  "iam service-accounts list"*) k=sa ;; "billing budgets list"*) k=budgets ;;
  "projects describe"*) echo 123; exit 0 ;; "billing projects describe"*) echo billingAccounts/AAA; exit 0 ;; *) echo "fake gcloud: unknown call $*" >&2; exit 9 ;;
esac
[ "$k" = "$FAKE_FAIL" ] && { echo "ERROR: (gcloud.$k) PERMISSION_DENIED" >&2; exit 1; }
cat "$FAKE_DIR/$k.json"
EOF
cat >"$T/bin/bq" <<'EOF'
#!/bin/bash
echo "bq $*" >>"$FAKE_LOG"
case "$1" in ls) echo "[]" ;; *) echo "fake bq: no call allowed but ls" >&2; exit 9 ;; esac
EOF
chmod +x "$T/bin/gcloud" "$T/bin/bq"

L='"owner": "demo-owner", "team": "demo-team", "purpose": "demo-app", "app": "demo-app"'
D='Runs it. docs/app-weekly.md. owner=demo-owner,team=demo-team,purpose=weekly-report-run,app=demo-app'
reset_fx() {
  cat >"$T/fx/run-service.json" <<EOF
[{"metadata": {"name": "demo-legacy", "labels": {$L, "cloud.googleapis.com/location": "us-east1"}, "annotations": {"run.googleapis.com/description": "Main service. docs/demo-app.md"}}},
 {"metadata": {"name": "other-model", "labels": {"app": "other-chatbot"}}}]
EOF
  echo "[{\"metadata\": {\"name\": \"app-weekly\", \"labels\": {$L, \"doc\": \"app-weekly-docs\"}}}]" >"$T/fx/run-job.json"
  echo "[{\"description\": \"$D\", \"httpTarget\": {\"uri\": \"https://x\"}, \"name\": \"projects/p/locations/us-east1/jobs/app-weekly-run\"}]" >"$T/fx/scheduler.json"
  echo "[{\"labels\": {$L}, \"name\": \"p-app-weekly\"}, {\"labels\": {\"app\": \"other-rag\"}, \"name\": \"p-other-rag\"}]" >"$T/fx/bucket.json"
  echo '[{"name": "README.md"}]' >"$T/fx/readme-p-app-weekly.json"
  echo '[{"name": "README.md"}]' >"$T/fx/readme-p-app-eval.json"
  echo "[{\"labels\": {\"app\": \"other-chatbot\"}, \"name\": \"projects/p/locations/us-east1/repositories/cloud-run-source-deploy\"}]" >"$T/fx/repo.json"
  echo '[{"labels": {"goog-managed-by": "artifact-analysis"}, "name": "projects/p/topics/container-analysis-notes-v1beta1"}]' >"$T/fx/topic.json"
  echo "[{\"description\": \"$D\", \"email\": \"app-weekly-runtime@p.iam.gserviceaccount.com\"}]" >"$T/fx/sa.json"
  echo '[{"displayName": "app-budget", "amount": {"specifiedAmount": {"units": "100", "currencyCode": "USD"}}, "budgetFilter": {"projects": ["projects/123"], "labels": {"app": ["demo-app"]}, "calendarPeriod": "MONTH"}}]' >"$T/fx/budgets.json"
}
reset_fx

run() {  # run <script> <FAKE_FAIL kind|none> [args]: stdout to $T/out, exit code to $T/rc
  local s=$1 f=$2; shift 2
  [ $# -gt 0 ] || set -- p us-east1 demo-app demo-legacy
  PATH="$T/bin:$PATH" FAKE_DIR="$T/fx" FAKE_LOG="$T/calls" FAKE_FAIL="$f" \
    bash "$HERE/$s" "$@" >"$T/out" 2>"$T/err"; echo $? >"$T/rc"
}
check "the fake gcloud and bq come first on PATH" '[ "$(PATH="$T/bin:$PATH" command -v gcloud)" = "$T/bin/gcloud" ] && [ "$(PATH="$T/bin:$PATH" command -v bq)" = "$T/bin/bq" ]'

# 1. Every demo-app resource labelled and documented. Other apps and Google topics are out of scope.
: >"$T/calls"
run audit.sh none
check "region and project reach gcloud in their places" 'grep -q "^run services list --region us-east1 --project p " $T/calls'
check "all labelled: exit 0" '[ "$(cat $T/rc)" = 0 ]'
check "all labelled: 5 in scope, 0 gaps" 'grep -q "^5 in scope for app=demo-app, 0 with gaps" $T/out'
check "other apps not listed" '! grep -qE "other-model|other-rag|cloud-run-source|container-analysis" $T/out'
check "in-scope bucket README queried" 'grep -q "storage objects list gs://p-app-weekly/README.md --project p --format=json" $T/calls'
check "out-of-scope bucket skipped" '! grep -q "p-other-rag" $T/calls'

# 2. One bucket lacks team, and carries the legacy app value.
echo '[{"labels": {"owner": "demo-owner", "purpose": "eval", "app": "demo-legacy"}, "name": "p-app-eval"}]' >"$T/fx/bucket.json"
run audit.sh none
check "one missing: exit 1" '[ "$(cat $T/rc)" = 1 ]'
check "one missing: row names team and the rename" 'grep -q "p-app-eval .*missing team + RENAME app=demo-legacy" $T/out'
check "one missing: 1 gap" 'grep -q "1 with gaps" $T/out'
run fixes.sh none
check "fixes: one printed command" '[ "$(wc -l <$T/out)" -eq 1 ]'
check "fixes: keeps purpose, fills team, renames app" 'grep -q "buckets update gs://p-app-eval --update-labels=owner=demo-owner,team=demo-team,purpose=eval,app=demo-app --project p" $T/out'

# 3. A gcloud error stops the run. It is never read as zero resources.
run audit.sh bucket
check "gcloud error: exit 2" '[ "$(cat $T/rc)" = 2 ]'
check "gcloud error: no table" '! grep -q "in scope" $T/out'
check "gcloud error: says why" 'grep -q PERMISSION_DENIED $T/err'
run fixes.sh sa
check "fixes on gcloud error: exit 2, prints nothing" '[ "$(cat $T/rc)" = 2 ] && [ ! -s $T/out ]'
run audit.sh bucket-readme
check "storage objects list error: exit 2, no table" '[ "$(cat $T/rc)" = 2 ] && ! grep -q "in scope" $T/out && grep -q PERMISSION_DENIED $T/err'
run fixes.sh bucket-readme
check "fixes on storage objects list error: exit 2, prints nothing" '[ "$(cat $T/rc)" = 2 ] && [ ! -s $T/out ]'

# 4. Read-only: no call made a write, and no script line holds a write verb outside printed text.
W='(create|update|delete|add-iam|set-iam|deploy)'
W_STORAGE='storage[[:space:]]+(cp|mv|rm|rsync)'
check "no write call reached gcloud" '! grep -qE "$W|(^|[[:space:]])(cp|mv|rm|rsync)([[:space:]]|$)" $T/calls'
check "no write verb outside print text" '! grep -nE "(^|[^[:alnum:]_])$W([^[:alnum:]_]|$)|$W_STORAGE" "$HERE"/audit.sh "$HERE"/fixes.sh "$HERE"/cost.sh "$HERE"/resolve_project.sh "$HERE"/scan.py | grep -vE ":[0-9]+:[[:space:]]*(#|print\(|echo )"'
check "scripts are ASCII" 'python3 -c "import sys; [open(f, \"rb\").read().decode(\"ascii\") for f in sys.argv[1:]]" "$HERE"/*.sh "$HERE"/scan.py "$HERE"/SKILL.md 2>/dev/null'

# 5. No default project, region or app: each is required and non-empty. A short call stops
#    with the usage line before any gcloud or bq call. "-" below stands for an empty argument.
bad() {  # bad <script> <args, "-" for empty>: run it and check the stop
  local s=$1 a=(); shift; for x; do [ "$x" = - ] && x=""; a+=("$x"); done
  : >"$T/calls"; run "$s" none "${a[@]}"
  check "$s $*: exit 2 with usage, no output, no call" '[ "$(cat $T/rc)" = 2 ] && grep -q "Usage:" $T/err && [ ! -s $T/out ] && [ ! -s $T/calls ]'
}
for s in audit.sh fixes.sh; do bad $s p us-east1; bad $s p us-east1 -; bad $s p - demo-app; bad $s - us-east1 demo-app; done
bad cost.sh p; bad cost.sh p -; bad cost.sh - demo-app
check "no default project, region or app in the code lines of the scripts" '! grep -nE "demo-|us-east1|AUDIT_REGION|(^|[^[:alnum:]_])(PROJECT|REGION|APP)=([^$]|[$][{][^}]+:?[-=][^}]+[}])" "$HERE"/audit.sh "$HERE"/fixes.sh "$HERE"/cost.sh "$HERE"/resolve_project.sh "$HERE"/scan.py | grep -vE ":[0-9]+:[[:space:]]*#"'
: >"$T/calls"; run audit.sh none p us-east1 demo-app
check "no legacy values: a resource with the old value is out of scope" '[ "$(cat $T/rc)" = 0 ] && grep -q "Legacy values: none" $T/out && ! grep -q p-app-eval $T/out && ! grep -q "storage objects list" $T/calls'

# 6. cost.sh past its guard, with no billing export: the budget covers app=demo-app only.
: >"$T/calls"; run cost.sh none p demo-app
check "cost: app in the budget, no legacy: exit 0, budget listed, no warning" '[ "$(cat $T/rc)" = 0 ] && grep -q "^Budget app-budget: 100 USD" $T/out && ! grep -q WARNING $T/out'
check "cost: the fake bq ran and the budget call names the project" 'grep -q "^bq ls --project_id=p" $T/calls && grep -q "^billing budgets list --billing-account=AAA --project p" $T/calls'
run cost.sh none p demo-app demo-legacy
check "cost: a legacy value outside the budget warns once" '[ "$(grep -c WARNING $T/out)" = 1 ] && grep -q "WARNING: spend labelled app=demo-legacy falls outside every budget" $T/out'
run cost.sh none p other-app
check "cost: an app in no budget warns" '[ "$(grep -c WARNING $T/out)" = 1 ] && grep -q "WARNING: no budget on this project filters on app=other-app" $T/out'

# 7. Bucket README.md checks: missing, noncurrent archived, soft-deleted, folder placeholder, versioned live.
reset_fx
echo '[]' >"$T/fx/readme-p-app-weekly.json"
run audit.sh none
check "bucket missing README.md: exit 1" '[ "$(cat $T/rc)" = 1 ] && grep -q "p-app-weekly .*missing live README.md" $T/out'
run fixes.sh none
check "bucket missing README.md: prints storage cp fix" 'grep -q "^gcloud storage cp <local-doc> gs://p-app-weekly/README.md --project p$" $T/out'

echo '[{"name": "README.md", "noncurrent_time": "2026-11-01T00:00:00Z"}]' >"$T/fx/readme-p-app-weekly.json"
run audit.sh none
check "bucket noncurrent-only README.md: exit 1" '[ "$(cat $T/rc)" = 1 ] && grep -q "p-app-weekly .*missing live README.md" $T/out'

echo '[{"name": "README.md", "soft_delete_time": "2026-11-01T00:00:00Z"}]' >"$T/fx/readme-p-app-weekly.json"
run audit.sh none
check "bucket soft-deleted README.md: exit 1" '[ "$(cat $T/rc)" = 1 ] && grep -q "p-app-weekly .*missing live README.md" $T/out'

echo '[{"name": "README.md", "timeDeleted": "2026-11-01T00:00:00Z"}]' >"$T/fx/readme-p-app-weekly.json"
run audit.sh none
check "bucket timeDeleted README.md: exit 1" '[ "$(cat $T/rc)" = 1 ] && grep -q "p-app-weekly .*missing live README.md" $T/out'

echo '[{"name": "README.md/"}]' >"$T/fx/readme-p-app-weekly.json"
run audit.sh none
check "bucket folder placeholder README.md/: exit 1" '[ "$(cat $T/rc)" = 1 ] && grep -q "p-app-weekly .*missing live README.md" $T/out'

echo '[{"name": "README.md", "noncurrent_time": "2026-11-01T00:00:00Z"}, {"name": "README.md"}]' >"$T/fx/readme-p-app-weekly.json"
run audit.sh none
check "bucket versioned with live README.md: exit 0" '[ "$(cat $T/rc)" = 0 ] && grep -q "0 with gaps" $T/out'

# 8. Non-bucket doc pointers (annotations, descriptions, labels) and GA fix commands.
reset_fx
echo "[{\"metadata\": {\"name\": \"demo-legacy\", \"labels\": {$L, \"doc\": \"demo-app-doc\"}}}]" >"$T/fx/run-service.json"
echo "[{\"labels\": {$L, \"doc_path\": \"demo_app_doc\"}, \"name\": \"projects/p/topics/demo-events\"}]" >"$T/fx/topic.json"
echo "[{\"labels\": {$L}, \"description\": \"Artifact repo. https://github.com/org/repo\", \"name\": \"projects/p/locations/us-east1/repositories/demo-repo\"}]" >"$T/fx/repo.json"
run audit.sh none
check "label-key and repo-desc doc pointers pass: exit 0" '[ "$(cat $T/rc)" = 0 ] && grep -q "^7 in scope for app=demo-app, 0 with gaps" $T/out'

reset_fx
ND='Runs it. owner=demo-owner,team=demo-team,purpose=weekly-report-run,app=demo-app'
echo "[{\"metadata\": {\"name\": \"demo-legacy\", \"labels\": {$L}}}]" >"$T/fx/run-service.json"
echo "[{\"metadata\": {\"name\": \"app-weekly\", \"labels\": {$L}}}]" >"$T/fx/run-job.json"
echo "[{\"description\": \"$ND\", \"httpTarget\": {\"uri\": \"https://x\"}, \"name\": \"projects/p/locations/us-east1/jobs/app-weekly-run\"}]" >"$T/fx/scheduler.json"
echo "[{\"description\": \"$ND\", \"email\": \"app-weekly-runtime@p.iam.gserviceaccount.com\"}]" >"$T/fx/sa.json"
echo "[{\"labels\": {$L, \"doc\": \"docs/bad.md\"}, \"name\": \"projects/p/topics/demo-events\"}]" >"$T/fx/topic.json"
echo "[{\"labels\": {$L}, \"name\": \"projects/p/locations/us-east1/repositories/demo-repo\"}]" >"$T/fx/repo.json"
run audit.sh none
check "missing non-bucket doc pointers: exit 1, 6 gaps" '[ "$(cat $T/rc)" = 1 ] && grep -q "6 with gaps" $T/out'
run fixes.sh none
check "scheduler fix preserves cost labels and adds doc pointer" 'grep -qE "scheduler jobs update http app-weekly-run .*--description=.*docs/demo-app\.md.*owner=demo-owner,team=demo-team,purpose=weekly-report-run,app=demo-app" $T/out'
check "sa fix preserves cost labels and adds doc pointer" 'grep -qE "iam service-accounts update app-weekly-runtime@p\.iam\.gserviceaccount\.com .*--description=.*docs/demo-app\.md.*owner=demo-owner,team=demo-team,purpose=weekly-report-run,app=demo-app" $T/out'
check "repo fix prints --description pointer" 'grep -q "artifacts repositories update demo-repo --location us-east1 --description=docs/demo-app.md --project p" $T/out'
check "run-service fix prints valid doc label" 'grep -qE "run services update demo-legacy --region us-east1 --update-labels=doc=[a-z0-9_-]{1,63} --project p" $T/out'
check "run-job fix prints valid doc label" 'grep -qE "run jobs update app-weekly --region us-east1 --update-labels=doc=[a-z0-9_-]{1,63} --project p" $T/out'
check "topic fix prints valid doc label" 'grep -qE "pubsub topics update demo-events --update-labels=doc=[a-z0-9_-]{1,63} --project p" $T/out'

# 9. Combined label + doc gap counts once per resource and prints both fixes / preserves labels.
reset_fx
echo '[]' >"$T/fx/readme-p-app-weekly.json"
echo '[{"labels": {"owner": "demo-owner", "purpose": "eval", "app": "demo-app"}, "name": "p-app-weekly"}]' >"$T/fx/bucket.json"
echo '[{"description": "Runs it. owner=demo-owner,purpose=weekly-report-run,app=demo-app", "httpTarget": {"uri": "https://x"}, "name": "projects/p/locations/us-east1/jobs/app-weekly-run"}]' >"$T/fx/scheduler.json"
run audit.sh none
check "combined label+doc gaps counted once per resource: 2 gaps" '[ "$(cat $T/rc)" = 1 ] && grep -q "2 with gaps" $T/out'
run fixes.sh none
check "combined bucket fix prints update and storage cp" 'grep -q "buckets update gs://p-app-weekly --update-labels=owner=demo-owner,team=demo-team,purpose=eval,app=demo-app --project p" $T/out && grep -q "gcloud storage cp <local-doc> gs://p-app-weekly/README.md --project p" $T/out'
check "combined scheduler fix fills team, preserves owner/purpose/app, adds doc" 'grep -qE "scheduler jobs update http app-weekly-run .*--description=.*docs/demo-app\.md.*owner=demo-owner,team=demo-team,purpose=weekly-report-run,app=demo-app" $T/out'

# The placeholder project: resolved from ./.env or the env var, else stop with no cloud call.
unset GCP_AUDIT_PROJECT; reset_fx; mkdir -p "$T/cwd"; cd "$T/cwd"
for s in audit.sh cost.sh fixes.sh; do
  a=(YOUR_PROJECT_ID us-east1 demo-app); [ $s = cost.sh ] && a=(YOUR_PROJECT_ID demo-app)
  rm -f .env; : >"$T/calls"; run $s none "${a[@]}"
  check "$s placeholder with no value: exit 2, clear message, no call" '[ "$(cat $T/rc)" = 2 ] && grep -q "set GCP_AUDIT_PROJECT" $T/err && [ ! -s $T/calls ]'
  echo "GCP_AUDIT_PROJECT=p" >.env; : >"$T/calls"; run $s none "${a[@]}"
  check "$s placeholder reads ./.env" 'grep -Eq -- "--project[= ]p( |$)|--project_id=p( |$)|billing projects describe p( |$)" $T/calls && ! grep -q YOUR_PROJECT_ID $T/calls'
  echo "GCP_AUDIT_PROJECT=p # note" >.env; : >"$T/calls"; run $s none "${a[@]}"
  check "$s drops a trailing comment and prints the source" '! grep -q "p#note" $T/calls && grep -q "audit project p (from ./.env)" $T/err'
  echo "GCP_AUDIT_PROJECT=file-p" >.env; : >"$T/calls"; GCP_AUDIT_PROJECT=p run $s none "${a[@]}"
  check "$s env var wins over ./.env" 'grep -q "audit project p (from env GCP_AUDIT_PROJECT)" $T/err && ! grep -q file-p $T/calls'
  b=("${a[@]}"); b[0]=p; : >"$T/calls"; GCP_AUDIT_PROJECT=env-p run $s none "${b[@]}"
  check "$s a real argument wins over env and file" '[ -s $T/calls ] && ! grep -qE "env-p|file-p" $T/calls'
done
cd - >/dev/null
check ".gitignore ignores .env" 'grep -qx "\.env" "$HERE/../../.gitignore"'

[ $fail = 0 ] && echo "all checks pass" || { echo "some checks failed"; exit 1; }
