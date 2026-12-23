# Sourced by audit.sh and cost.sh. The placeholder YOUR_PROJECT_ID means: read your project id from
# env GCP_AUDIT_PROJECT, else from a GCP_AUDIT_PROJECT=<your project id> line in ./.env (see
# .env.example). No value: stop before any cloud call. A value found here is printed to stderr.
if [ "$PROJECT" = YOUR_PROJECT_ID ]; then
  from="env GCP_AUDIT_PROJECT" PROJECT=${GCP_AUDIT_PROJECT:-}
  [ -n "$PROJECT" ] || { from=./.env; PROJECT=$(sed -n 's/^GCP_AUDIT_PROJECT=//p' .env 2>/dev/null | tail -1 | sed 's/#.*//' | tr -d "\"' \r" || true); }
  case "$PROJECT" in
    ""|YOUR_PROJECT_ID) echo "ERROR: set GCP_AUDIT_PROJECT (env var, or a GCP_AUDIT_PROJECT=<your project id> line in ./.env), or pass the project id" >&2; exit 2 ;;
  esac
  echo "audit project $PROJECT (from $from)" >&2
fi
