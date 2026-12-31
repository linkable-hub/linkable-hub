#!/usr/bin/env python3
"""Validate devices/registry.yaml, print Markdown tables, and look up a lamp.

  scripts/registry_table.py                 print the tables
  scripts/registry_table.py --check         validate, and fail if docs/SUPPORTED_DEVICES.md is out of date
  scripts/registry_table.py --write         validate and rewrite docs/SUPPORTED_DEVICES.md
  scripts/registry_table.py --lookup TEXT   find boards by advertised name, MAC prefix, app, brand,
                                            product, model number or FastCon device type ID
"""
import fnmatch
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "devices" / "registry.yaml"
DOC = ROOT / "docs" / "SUPPORTED_DEVICES.md"
STATUSES = ("works", "partial", "untested", "unsupported")
REQUIRED = ("model", "protocol", "identify", "sold_as", "status", "features", "pixels",
            "tested_by", "tested_on", "notes")
IDENTIFY = ("advertised_name", "mac_prefixes", "apps", "gatt_service")
IDENTIFY_OPTIONAL = ("type_ids",)   # FastCon device type IDs a lamp reports at pairing
SOLD_AS = ("brand", "product", "model_number", "source", "status", "evidence", "reports")
SOLD_STATUSES = ("candidate", "reported", "verified", "not_working")
EVIDENCE_TYPES = ("app_named", "ble_name", "same_images", "manual", "user_post")
REPORT_RESULTS = ("works", "partial", "does_not_work")
REPORT_FIELDS = ("result", "by", "date", "ref", "firmware", "notes")
REPORT_OPTIONAL = {"bench", "resolved", "self_test"}
VERIFY_THRESHOLD = 3   # distinct people with a positive ("works") report; documented in devices/README.md
REPORT_LINK = ".github/ISSUE_TEMPLATE/compatibility-report.yml"
FEATURES = ("power", "color", "brightness", "effects", "per_led", "state_readback")
MAC_PREFIX = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){2}$")
HEADER = """# Supported devices

Generated from [devices/registry.yaml](../devices/registry.yaml) by `scripts/registry_table.py --write`.
Do not edit by hand. Status meanings and how to identify your lamp are in
[devices/README.md](../devices/README.md).

## Boards

"""


USERNAME = re.compile(r"^(?!-)(?!.*--)[A-Za-z0-9-]{1,39}(?<!-)$")


def norm_user(by):
    """Normalized GitHub username (no whitespace or leading @, lowercase), or None if not a valid one."""
    if not isinstance(by, str):
        return None
    u = by.strip().lstrip("@").lower()
    return u if USERNAME.match(u) else None


def compute_status(sold, maintainers=frozenset()):
    """Trust-ladder status for one sold_as entry, computed from its reports.

    not_working is a maintainer decision (different hardware/protocol) and is kept as stored.
    An unresolved does_not_work report blocks verified on every path. verified: a "works" report
    with bench exactly true by a maintainer, or >= VERIFY_THRESHOLD distinct people with a "works"
    report. reported: at least one works/partial report.
    """
    if sold.get("status") == "not_working":
        return "not_working"
    reports = sold.get("reports") or []
    blocked = any(r["result"] == "does_not_work" and not r.get("resolved") for r in reports)
    if not blocked:
        if any(r["result"] == "works" and r.get("bench") is True and norm_user(r["by"]) in maintainers
               for r in reports):
            return "verified"
        works = {norm_user(r["by"]) for r in reports if r["result"] == "works"} - {None}
        if len(works) >= VERIFY_THRESHOLD:
            return "verified"
    if any(r["result"] in ("works", "partial") for r in reports):
        return "reported"
    return "candidate"


def report_counts(sold):
    c = {"works": 0, "partial": 0, "does_not_work": 0}
    for r in sold["reports"]:
        c[r["result"]] += 1
    return c


def validate(data):
    errors = []
    maintainers = set()
    raw = data.get("maintainers") if isinstance(data, dict) else None
    if not isinstance(raw, list) or not raw or any(norm_user(u) is None for u in raw):
        errors.append("registry: top-level 'maintainers' must be a non-empty list of GitHub usernames")
    else:
        maintainers = {norm_user(u) for u in raw}
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list) or not models:
        raise ValueError("registry.yaml: top-level 'models' list is missing")
    for i, m in enumerate(models):
        name = m.get("model", f"#{i}")
        for k in REQUIRED:
            if k not in m:
                errors.append(f"{name}: missing field '{k}'")
        if m.get("status") not in STATUSES:
            errors.append(f"{name}: status must be one of {STATUSES}")
        feats = m.get("features")
        if not isinstance(feats, dict) or set(feats) != set(FEATURES):
            errors.append(f"{name}: features must have exactly {FEATURES}")
        elif not all(isinstance(v, bool) for v in feats.values()):
            errors.append(f"{name}: feature values must be true/false")
        ident = m.get("identify")
        if not isinstance(ident, dict) or not set(IDENTIFY) <= set(ident) <= set(IDENTIFY) | set(IDENTIFY_OPTIONAL):
            errors.append(f"{name}: identify must have exactly {IDENTIFY} (optional {IDENTIFY_OPTIONAL})")
        else:
            if not isinstance(ident["advertised_name"], str):
                errors.append(f"{name}: identify.advertised_name must be a string")
            if not isinstance(ident["apps"], list):
                errors.append(f"{name}: identify.apps must be a list")
            pre = ident["mac_prefixes"]
            if not isinstance(pre, list) or not all(isinstance(p, str) and MAC_PREFIX.match(p) for p in pre):
                errors.append(f"{name}: identify.mac_prefixes must be a list of 3-byte prefixes like BE:28:4A")
            if "type_ids" in ident:
                tids = ident["type_ids"]
                if m.get("protocol") != "fastcon":
                    errors.append(f"{name}: identify.type_ids is only for the fastcon protocol")
                elif (not isinstance(tids, list) or not tids
                      or not all(type(t) is int and 0 <= t <= 0xFFFF for t in tids) or len(set(tids)) != len(tids)):
                    errors.append(f"{name}: identify.type_ids must be a non-empty list of distinct integers 0..65535")
        sold = m.get("sold_as")
        if not isinstance(sold, list):
            errors.append(f"{name}: sold_as must be a list")
        else:
            for s in sold:
                if not isinstance(s, dict) or set(s) != set(SOLD_AS):
                    errors.append(f"{name}: each sold_as needs exactly {SOLD_AS}")
                    continue
                if not (s["brand"] and s["product"] and s["source"]):
                    errors.append(f"{name}: sold_as needs brand, product and source")
                errors.extend(_validate_sold(name, s, maintainers))
        if m.get("status") in ("works", "partial") and not (m.get("tested_by") and m.get("tested_on")):
            errors.append(f"{name}: works/partial needs tested_by and tested_on")
    if errors:
        raise ValueError("registry.yaml invalid:\n  " + "\n  ".join(errors))
    return models


def _validate_sold(name, s, maintainers):
    errs = []
    if s["status"] not in SOLD_STATUSES:
        errs.append(f"{name}: sold_as status must be one of {SOLD_STATUSES}")
        return errs
    ev, reps = s["evidence"], s["reports"]
    if not isinstance(ev, list) or not isinstance(reps, list):
        return [f"{name}: sold_as evidence and reports must be lists"]
    for e in ev:
        if not isinstance(e, dict) or set(e) != {"type", "note", "url"} or e["type"] not in EVIDENCE_TYPES:
            errs.append(f"{name}: evidence needs type {EVIDENCE_TYPES}, note, url")
    refs = {}
    for r in reps:
        if not isinstance(r, dict) or not set(REPORT_FIELDS) <= set(r) or not set(r) <= set(REPORT_FIELDS) | REPORT_OPTIONAL:
            errs.append(f"{name}: each report needs {REPORT_FIELDS} (optional {', '.join(sorted(REPORT_OPTIONAL))})")
            continue
        user = norm_user(r["by"])
        if r["result"] not in REPORT_RESULTS or not r["date"]:
            errs.append(f"{name}: report result must be one of {REPORT_RESULTS} and have a date")
        if user is None:
            errs.append(f"{name}: report 'by' must be a valid GitHub username, got {r['by']!r}")
        for flag in ("bench", "resolved"):
            if flag in r and not isinstance(r[flag], bool):
                errs.append(f"{name}: report {flag} must be true or false")
        # A self-test report's check line (docs/SELF_TEST.md): it identifies the pasted block; it does not count extra.
        if "self_test" in r and not (isinstance(r["self_test"], str) and re.fullmatch(r"[0-9a-f]{8}", r["self_test"])):
            errs.append(f"{name}: report self_test must be the report's crc32 (8 lowercase hex digits)")
        if r.get("bench") is True and user not in maintainers:
            errs.append(f"{name}: bench report by {r['by']!r} is not a maintainer")
        ref = r["ref"]
        if ref is None:
            if r.get("bench") is not True:
                errs.append(f"{name}: a non-bench report needs a ref (issue or PR URL)")
        elif not isinstance(ref, str) or not re.match(r"^https?://\S+$", ref):
            errs.append(f"{name}: report ref must be an http(s) URL")
        elif user is not None:
            if refs.setdefault(ref, user) != user:
                errs.append(f"{name}: ref {ref} backs reports from more than one person")
    if errs:
        return errs
    computed = compute_status(s, maintainers)
    if s["status"] != "not_working" and s["status"] != computed:
        errs.append(f"{name} / {s['product'][:40]}: stored status '{s['status']}' but reports give "
                    f"'{computed}' (statuses are computed, do not promote by hand)")
    if s["status"] == "candidate" and not ev:
        errs.append(f"{name}: a candidate needs at least one evidence entry")
    return errs


def load():
    return validate(yaml.safe_load(REGISTRY.read_text()))


def table(models):
    mark = lambda v: "yes" if v else "no"
    rows = ["| Model | Advertised name | MAC prefixes | Protocol | Apps | Status | On/off | Color | Brightness | Effects | Per-LED | State readback | Pixels | Tested by | Notes |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for m in models:
        f, i = m["features"], m["identify"]
        tested = f"@{m['tested_by']} ({m['tested_on']})" if m["tested_by"] else "-"
        rows.append("| " + " | ".join([
            m["model"], f"`{i['advertised_name']}`" + (f" (type IDs {', '.join(map(str, i['type_ids']))})"
                                                        if i.get("type_ids") else ""), ", ".join(i["mac_prefixes"]) or "-", m["protocol"],
            ", ".join(i["apps"]) or "-", m["status"], mark(f["power"]), mark(f["color"]),
            mark(f["brightness"]), mark(f["effects"]), mark(f["per_led"]), mark(f["state_readback"]),
            str(m["pixels"]) if m["pixels"] else "-", tested, m["notes"] or "-"]) + " |")
    return "\n".join(rows) + "\n"


def _counts_text(sold):
    c = report_counts(sold)
    return f"{c['works']} works, {c['partial']} partial, {c['does_not_work']} does not work"


def sold_table(models, statuses=("verified", "not_working")):
    rows = ["| Brand | Product (listing) | Model number | Source | Status | Reports | Board | Protocol |",
            "|---|---|---|---|---|---|---|---|"]
    for m in models:
        for sd in m["sold_as"]:
            if sd["status"] in statuses:
                rows.append("| " + " | ".join([sd["brand"], sd["product"], sd["model_number"] or "-", sd["source"],
                                               sd["status"], _counts_text(sd), m["model"], m["protocol"]]) + " |")
    return "\n".join(rows) + "\n"


def render(models):
    cand = sold_table(models, ("candidate", "reported"))
    has_cand = cand.count("\n") > 2
    return (HEADER + table(models) + "\n## Sold as (verified)\n\nThe same board is often resold under other "
            "brand names. Statuses are computed from community reports: `verified` needs "
            f"{VERIFY_THRESHOLD} positive reports from different people with no unresolved failure, or a "
            "maintainer bench test (also blocked by an unresolved failure). A bench test is the maintainer's own word: "
            "unless the registry links a report, there is no public record of it to check. See "
            "[devices/README.md](../devices/README.md).\n\n" + sold_table(models)
            + "\n## Possibly compatible (help us confirm)\n\nThese products probably use a supported board "
            "but are not verified yet. **If you own one, a compatibility report would help**: open the "
            "[compatibility report form](../.github/ISSUE_TEMPLATE/compatibility-report.yml) "
            f"(new issue -> Compatibility report). {VERIFY_THRESHOLD} reports from different people and no open does-not-work report move a product to verified.\n\n"
            + (cand if has_cand else "None yet.\n"))


def _norm_mac(text):
    """First three bytes of a MAC-like string as 'AA:BB:CC', or None."""
    hexs = re.sub(r"[^0-9A-Fa-f]", "", text)
    if re.fullmatch(r"[0-9A-Fa-f:\-\s]+", text) and len(hexs) >= 6:
        h = hexs[:6].upper()
        return f"{h[0:2]}:{h[2:4]}:{h[4:6]}"
    return None


def lookup(models, text):
    """Return [(model_dict, [reasons])] for boards matching text (case-insensitive)."""
    q = text.strip().lower()
    mac = _norm_mac(text.strip())
    out = []
    for m in models:
        why = []
        i = m["identify"]
        pat = i["advertised_name"].lower()
        if pat != "unknown":
            if fnmatch.fnmatch(q, pat):
                why.append("advertised name")
        if mac and mac in i["mac_prefixes"]:
            why.append("MAC prefix")
        if q.isdigit() and int(q) in (i.get("type_ids") or []):
            why.append("device type ID")
        if any(q == a.lower() or (len(q) >= 4 and q in a.lower()) for a in i["apps"]):
            why.append("app")
        if q and m["model"].lower() == q:
            why.append("model")
        for s in m["sold_as"]:
            fields = {"brand": s["brand"], "listing": s["product"], "model number": s["model_number"]}
            for label, val in fields.items():
                if val and not val.startswith("(") and len(q) >= 4 and q in val.lower():
                    why.append(f"{label} ({s['brand']})")
        if why:
            out.append((m, sorted(set(why))))
    return out


def main(argv):
    models = load()
    if "--lookup" in argv:
        text = " ".join(argv[argv.index("--lookup") + 1:])
        res = lookup(models, text)
        if not res:
            print(f"no board matches '{text}'. See devices/README.md to report a new one.")
            if text.strip().lower().startswith("melk-"):
                print("Hint: a MELK- name is probably the elk_bledom protocol, but this model is untested.")
            return 1
        for m, why in res:
            print(f"{m['model']}  protocol={m['protocol']}  status={m['status']}  (matched: {', '.join(why)})")
            for sd in m["sold_as"]:
                print(f"  sold as: {sd['brand']} - {sd['product']}: {sd['status']} ({_counts_text(sd)})")
                if sd["status"] in ("candidate", "reported"):
                    print(f"    Not verified yet. If you own this, a compatibility report would help: {REPORT_LINK}")
        return 0
    out = render(models)
    if "--write" in argv:
        DOC.write_text(out)
        print(f"wrote {DOC}")
    elif "--check" in argv:
        if not DOC.exists() or DOC.read_text() != out:
            print("docs/SUPPORTED_DEVICES.md is out of date: run scripts/registry_table.py --write")
            return 1
        print("registry ok, SUPPORTED_DEVICES.md up to date")
    else:
        print(out)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except ValueError as e:
        sys.exit(str(e))
