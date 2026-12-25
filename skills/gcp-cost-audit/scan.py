"""Read the JSON that audit.sh fetched and report label and doc gaps for one app.

Usage (from audit.sh):
  python3 scan.py --list-buckets <dir> <project> <region> <app> <legacy,values>
  python3 scan.py <dir> <project> <region> <app> <legacy,values> <table|fixes>
It reads only the files in <dir>. It runs no command. In fixes mode it prints commands as text.
"""
import collections
import json
import os
import re
import shlex
import sys

KEYS = ("owner", "team", "purpose", "app")
DESC_KINDS = {"scheduler", "sa"}  # no labels: key=value pairs live in the description
PAIR = re.compile(r"\b(owner|team|purpose|app)=([A-Za-z0-9_.-]+)")
DOC_LABEL_KEYS = ("doc", "doc_path", "doc_url", "doc_repo")
DOC_LABEL_VAL = re.compile(r"^[a-z0-9_-]{1,63}$")
DOC_TEXT_RE = re.compile(
    r"\bdocs/\S+|\bREADME\.md\b|\b(?:doc|doc_path|doc_url)=[^\s,;)]+|https?://github\.com/\S+"
)


def rows(d):
    for kind in ("run-service", "run-job", "scheduler", "bucket", "repo", "topic", "sa"):
        with open(os.path.join(d, kind + ".json"), encoding="utf-8") as fh:
            items = json.load(fh)
        for item in items:
            meta = item.get("metadata", item)
            name = item.get("email") or meta["name"].rsplit("/", 1)[-1]
            desc = item.get("description", "")
            annotations = dict(meta.get("annotations") or {})
            labels = dict(PAIR.findall(desc)) if kind in DESC_KINDS else dict(meta.get("labels") or {})
            if kind == "topic" and "goog-managed-by" in labels:
                continue  # made and labelled by Google
            target = "pubsub" if "pubsubTarget" in item else "app-engine" if "appEngineHttpTarget" in item else "http"
            yield {
                "kind": kind,
                "name": name,
                "desc": desc,
                "annotations": annotations,
                "labels": labels,
                "target": target,
            }


def in_scope(r, app, legacy, hint):
    have = r["labels"].get("app")
    return have == app or have in legacy or (not have and hint in r["name"])


def short(name):
    return name.split("@")[0]  # a service account email prints as its account id


def purpose_from_name(name, project, hint):
    base = name.split("@")[0].replace(project + "-", "")
    return re.sub(r"^%s-" % re.escape(hint), "", base) or base


def has_live_readme(path):
    """Return True when path holds at least one live root README.md object."""
    if not os.path.exists(path):
        return False
    with open(path, encoding="utf-8") as fh:
        raw = fh.read().strip()
    items = json.loads(raw) if raw else []
    if not isinstance(items, list):
        return False
    return any(
        isinstance(obj, dict)
        and obj.get("name") == "README.md"
        and not obj.get("noncurrent_time")
        and not obj.get("soft_delete_time")
        and not obj.get("timeDeleted")
        for obj in items
    )


def has_doc(r, bucket_readme_ok):
    """Return True when an in-scope resource has a live README or doc pointer."""
    k = r["kind"]
    if k == "bucket":
        return bucket_readme_ok.get(r["name"], False)
    if k in ("scheduler", "sa", "repo") and DOC_TEXT_RE.search(r["desc"]):
        return True
    if k in ("run-service", "run-job") and any(
        isinstance(v, str) and DOC_TEXT_RE.search(v) for v in r["annotations"].values()
    ):
        return True
    if k in ("run-service", "run-job", "repo", "topic"):
        lab = r["labels"]
        return any(
            bool(lab.get(dk)) and bool(DOC_LABEL_VAL.match(str(lab[dk])))
            for dk in DOC_LABEL_KEYS
        )
    return False


def doc_label_slug(app):
    """Build a valid GCP label value slug for doc=<slug>."""
    slug = re.sub(r"[^a-z0-9_-]+", "-", f"{app}-docs".lower()).strip("_-")
    return (slug or "docs")[:63]


def load_bucket_readmes(d, mine):
    """Map each in-scope bucket name to whether it has a live README.md."""
    in_scope_buckets = [r["name"] for r in mine if r["kind"] == "bucket"]
    buckets_file = os.path.join(d, "in-scope-buckets.txt")
    if os.path.exists(buckets_file):
        with open(buckets_file, encoding="utf-8") as fh:
            listed = [ln.strip() for ln in fh if ln.strip()]
    else:
        listed = in_scope_buckets
    return {
        b: has_live_readme(os.path.join(d, f"bucket-readme-{i}.json"))
        for i, b in enumerate(listed)
    }


def main():
    args = sys.argv[1:]
    list_buckets = "--list-buckets" in args
    if list_buckets:
        args = [a for a in args if a != "--list-buckets"]
        if len(args) == 5:
            args.append("table")
    d, project, region, app, legacy, mode = args
    legacy = set(filter(None, legacy.split(",")))
    hint = app.split("-")[0]
    mine = [r for r in rows(d) if in_scope(r, app, legacy, hint)]
    if list_buckets:
        for r in mine:
            if r["kind"] == "bucket":
                print(r["name"])
        return 0

    bucket_readme_ok = load_bucket_readmes(d, mine)
    common = {k: collections.Counter(r["labels"][k] for r in mine if k in r["labels"]) for k in ("owner", "team")}
    gaps = 0
    if mode == "table":
        print("%-12s %-42s %-16s %s" % ("KIND", "NAME", "APP", "STATUS"))
    for r in mine:
        lab = r["labels"]
        missing = [k for k in KEYS if k not in lab or (k == "app" and lab[k] != app)]
        doc_gap = not has_doc(r, bucket_readme_ok)
        if not missing and not doc_gap:
            if mode == "table":
                print("%-12s %-42s %-16s %s" % (r["kind"], short(r["name"]), lab["app"], "ok"))
            continue
        gaps += 1
        want = {"app": app, "purpose": purpose_from_name(r["name"], project, hint)}
        for k, c in common.items():
            want[k] = c.most_common(1)[0][0] if c else "CHANGE_ME_" + k
        fix = {k: (want[k] if k in missing else lab[k]) for k in KEYS}
        absent = [k for k in KEYS if k not in lab]
        parts = ["missing " + ",".join(absent)] if absent else []
        if lab.get("app") in legacy:
            parts.append("RENAME app=%s" % lab["app"])
        if doc_gap:
            parts.append("missing live README.md" if r["kind"] == "bucket" else "missing doc")
        status = " + ".join(parts)
        if mode == "table":
            hint_str = (" (suggest purpose=%s)" % fix["purpose"]) if missing else ""
            print("%-12s %-42s %-16s %s%s" % (r["kind"], short(r["name"]), lab.get("app", "-"), status, hint_str))
        else:
            print_fix(r, fix, project, region, app, bool(missing), doc_gap)
    if mode == "table":
        print("%d in scope for app=%s, %d with gaps. Legacy values: %s" % (len(mine), app, gaps, ",".join(sorted(legacy)) or "none"))
    return 1 if gaps and mode == "table" else 0


def print_fix(r, fix, project, region, app, label_gap, doc_gap):
    """Print valid GA gcloud remediation commands without executing them."""
    pairs = ",".join("%s=%s" % (k, fix[k]) for k in KEYS)
    n, p, loc = shlex.quote(r["name"]), shlex.quote(project), shlex.quote(region)
    k = r["kind"]
    if k in DESC_KINDS:
        text = PAIR.sub("", r["desc"]).strip(" ,.")
        parts = ([text] if text else []) + ([f"docs/{app}.md"] if doc_gap else []) + [pairs]
        desc = shlex.quote(". ".join(parts))
    if k == "bucket":
        if label_gap:
            print(f"gcloud storage buckets update gs://{r['name']} --update-labels={pairs} --project {p}")
        if doc_gap:
            print(f"gcloud storage cp <local-doc> gs://{r['name']}/README.md --project {p}")
    elif k in ("run-service", "run-job", "topic"):
        dslug = doc_label_slug(app)
        lbl = pairs if not doc_gap else (f"{pairs},doc={dslug}" if label_gap else f"doc={dslug}")
        if k == "run-service":
            print(f"gcloud run services update {n} --region {loc} --update-labels={lbl} --project {p}")
        elif k == "run-job":
            print(f"gcloud run jobs update {n} --region {loc} --update-labels={lbl} --project {p}")
        else:
            print(f"gcloud pubsub topics update {n} --update-labels={lbl} --project {p}")
    elif k == "repo":
        base = r["desc"].strip(" .")
        rdesc = shlex.quote(f"{base}. docs/{app}.md" if base else f"docs/{app}.md")
        if label_gap and doc_gap:
            print(f"gcloud artifacts repositories update {n} --location {loc} --update-labels={pairs} --description={rdesc} --project {p}")
        elif label_gap:
            print(f"gcloud artifacts repositories update {n} --location {loc} --update-labels={pairs} --project {p}")
        else:
            print(f"gcloud artifacts repositories update {n} --location {loc} --description={rdesc} --project {p}")
    elif k == "scheduler":
        print(f"gcloud scheduler jobs update {r['target']} {n} --location {loc} --description={desc} --project {p}")
    elif k == "sa":
        print(f"gcloud iam service-accounts update {n} --description={desc} --project {p}")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors=stream.errors)
    sys.exit(main())
