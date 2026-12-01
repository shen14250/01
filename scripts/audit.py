#!/usr/bin/env python3
"""Mechanical result audit for the scientific-reading/writing skills.

Usage:
  python3 scripts/audit.py --kind KIND --case /input/case.json \
      --result /app/output/result.json --report /app/work/audit.json

The audit checks structure, source locators, protected tokens and cross-field
consistency. It never supplies task content and never replaces semantic review.
Only the Python standard library is used.
"""
import argparse
from collections import Counter
import json
import os
import re
import sys

KINDS = {"parse", "translation", "notes", "nanopub", "graph", "polish",
         "refs", "intro", "methods", "latex"}
STATUSES = {"success", "partial", "failed"}


def nonempty(value):
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    return True


def walk_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            if not str(key).startswith("_"):
                yield from walk_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_strings(item)


def protected_tokens(text):
    """Numbers, citations and figure/equation labels that must survive editing."""
    if not isinstance(text, str):
        return Counter()
    patterns = [
        r"\[[0-9]+(?:\s*[-–,;]\s*[0-9]+)*\]",
        r"\b(?:Fig(?:ure)?|Table|Eq(?:uation)?)\.?\s*\(?\d+[A-Za-z]?\)?",
        r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?%?",
    ]
    tokens = []
    for pattern in patterns:
        tokens.extend(re.findall(pattern, text, flags=re.I))
    return Counter(token.replace(" ", "") for token in tokens)


def get(mapping, key):
    return mapping.get(key) if isinstance(mapping, dict) else None


def require_list(report, data, key):
    value = data.get(key)
    if not isinstance(value, list) or not value:
        report["errors"].append(f"{key} must be a non-empty array")
        return []
    return value


def audit_domain(kind, data, report, original):
    errors, warnings = report["errors"], report["warnings"]
    if kind == "parse":
        elements = require_list(report, data, "elements")
        ids = [get(e, "id") for e in elements]
        if len(ids) != len(set(ids)):
            errors.append("elements contains duplicate ids")
        for i, item in enumerate(elements):
            for field in ("id", "page", "kind", "text"):
                if not nonempty(get(item, field)):
                    errors.append(f"elements[{i}] missing {field}")
            if not nonempty(get(item, "bbox")):
                warnings.append(f"elements[{i}] has no bbox; supply another exact locator")
        for i, table in enumerate(data.get("tables") or []):
            rows = get(table, "rows") or []
            widths = {len(row) for row in rows if isinstance(row, list)}
            if len(widths) > 1:
                warnings.append(f"tables[{i}] has inconsistent row widths")

    elif kind == "translation":
        rows = require_list(report, data, "translation")
        seen = set()
        for i, row in enumerate(rows):
            if not isinstance(row, dict):
                errors.append(f"translation[{i}] must be an object")
                continue
            rid = row.get("id") or f"index-{i}"
            if rid in seen:
                errors.append(f"translation duplicate id {rid}")
            seen.add(rid)
            source = row.get("source")
            target = row.get("text")
            if not nonempty(source) or not nonempty(target):
                errors.append(f"translation[{i}] missing source or text")
                continue
            missing = protected_tokens(source) - protected_tokens(target)
            added = protected_tokens(target) - protected_tokens(source)
            if missing:
                errors.append(f"translation[{i}] lost protected tokens: {dict(missing)}")
            if added:
                warnings.append(f"translation[{i}] added tokens; verify: {dict(added)}")
        terms = data.get("terminology_table") or []
        canonical = {}
        for i, term in enumerate(terms):
            source = get(term, "source_term")
            target = get(term, "canonical")
            if not nonempty(source) or not nonempty(target):
                warnings.append(f"terminology_table[{i}] is incomplete")
            elif source in canonical and canonical[source] != target:
                errors.append(f"terminology conflict for {source}")

    elif kind == "notes":
        card = data.get("paper_card")
        if not isinstance(card, dict):
            errors.append("paper_card must be an object")
        else:
            for key in ("research_question", "data", "methods", "main_findings", "limitations", "scope"):
                if not nonempty(card.get(key)):
                    warnings.append(f"paper_card.{key} is empty; report not-available explicitly")
        require_list(report, data, "sections")
        points = require_list(report, data, "knowledge_points")
        for i, point in enumerate(points):
            for key in ("claim", "evidence", "anchor"):
                if not nonempty(get(point, key)):
                    errors.append(f"knowledge_points[{i}] missing {key}")
            if not isinstance(get(point, "derived"), bool):
                warnings.append(f"knowledge_points[{i}].derived should be boolean")

    elif kind == "nanopub":
        pubs = require_list(report, data, "nanopubs")
        for i, pub in enumerate(pubs):
            assertion = get(pub, "assertion") or {}
            for key in ("subject", "predicate", "object", "context"):
                if not nonempty(assertion.get(key)):
                    errors.append(f"nanopubs[{i}].assertion missing {key}")
            evidence = get(pub, "evidence")
            if not isinstance(evidence, dict):
                errors.append(f"nanopubs[{i}] has no evidence object")
            else:
                for key in ("quote", "anchor", "type"):
                    if not nonempty(evidence.get(key)):
                        errors.append(f"nanopubs[{i}].evidence missing {key}")
            provenance = get(pub, "provenance") or {}
            for key in ("title", "authors", "year"):
                if not nonempty(provenance.get(key)):
                    warnings.append(f"nanopubs[{i}].provenance missing {key}")

    elif kind == "graph":
        nodes = require_list(report, data, "nodes")
        edges = require_list(report, data, "edges")
        node_ids = [get(node, "id") for node in nodes]
        if len(node_ids) != len(set(node_ids)):
            errors.append("nodes contains duplicate ids")
        known = set(node_ids)
        for collection, label in ((nodes, "nodes"), (edges, "edges")):
            for i, item in enumerate(collection):
                for key in ("source_id", "paragraph_id", "quote"):
                    if not nonempty(get(item, key)):
                        errors.append(f"{label}[{i}] missing {key}")
        for i, edge in enumerate(edges):
            for key in ("head", "relation", "tail", "evidence_type"):
                if not nonempty(get(edge, key)):
                    errors.append(f"edges[{i}] missing {key}")
            for endpoint in ("head", "tail"):
                if get(edge, endpoint) not in known:
                    errors.append(f"edges[{i}].{endpoint} does not reference a node id")
        queries = data.get("queries") or []
        if not queries:
            warnings.append("queries is empty; execute the case-requested graph queries")
        for i, query in enumerate(queries):
            if not nonempty(get(query, "query")):
                warnings.append(f"queries[{i}] missing query statement")

    elif kind == "polish":
        if not nonempty(data.get("polished_text")):
            errors.append("polished_text is empty")
        edits = require_list(report, data, "edits")
        for i, edit in enumerate(edits):
            for key in ("original", "revised", "type", "reason"):
                if not nonempty(get(edit, key)):
                    errors.append(f"edits[{i}] missing {key}")
            before, after = get(edit, "original"), get(edit, "revised")
            if isinstance(before, str) and isinstance(after, str):
                if protected_tokens(before) != protected_tokens(after):
                    errors.append(f"edits[{i}] changed protected numbers/citations/labels")
        if original:
            for i, edit in enumerate(edits):
                before = get(edit, "original")
                if isinstance(before, str) and before and before not in original:
                    warnings.append(f"edits[{i}].original is not an exact substring of the supplied original")

    elif kind == "refs":
        if not nonempty(data.get("manuscript")):
            errors.append("manuscript is empty")
        references = require_list(report, data, "references")
        require_list(report, data, "citation_map")
        dois = {}
        for i, ref in enumerate(references):
            doi = get(ref, "doi")
            if isinstance(doi, str) and doi.strip() and doi.lower() != "unknown":
                norm = doi.lower().strip().removeprefix("https://doi.org/").removeprefix("doi:")
                if norm in dois:
                    errors.append(f"duplicate DOI in references[{dois[norm]}] and references[{i}]")
                dois[norm] = i
        for i, item in enumerate(data.get("citation_map") or []):
            for key in ("citation", "claim", "position", "match"):
                if not nonempty(get(item, key)):
                    warnings.append(f"citation_map[{i}] missing {key}")

    elif kind == "intro":
        if not nonempty(data.get("introduction")):
            errors.append("introduction is empty")
        gap = data.get("background_gap") or {}
        if not nonempty(get(gap, "gap")) or not nonempty(get(gap, "derivation")):
            errors.append("background_gap requires gap and derivation")
        groups = require_list(report, data, "related_work_groups")
        for i, group in enumerate(groups):
            if not nonempty(get(group, "entries")):
                errors.append(f"related_work_groups[{i}] has no entries")
        contributions = require_list(report, data, "contributions")
        for i, item in enumerate(contributions):
            for key in ("claim", "evidence", "scope"):
                if not nonempty(get(item, key)):
                    errors.append(f"contributions[{i}] missing {key}")
        if not data.get("citation_map"):
            warnings.append("citation_map is empty")

    elif kind == "methods":
        if not nonempty(data.get("methods_section")):
            errors.append("methods_section is empty")
        require_list(report, data, "steps")
        parameters = require_list(report, data, "parameters")
        for i, parameter in enumerate(parameters):
            for key in ("name", "value", "target", "source"):
                if not nonempty(get(parameter, key)):
                    errors.append(f"parameters[{i}] missing {key}")
        for key in ("datasets", "controls"):
            if not isinstance(data.get(key), list):
                errors.append(f"{key} must be an array; use an explicit gap when unavailable")
        repro = data.get("reproducibility") or {}
        for key in ("code_version", "environment", "seed", "commands", "data_access"):
            if key not in repro:
                warnings.append(f"reproducibility.{key} absent; record value or explicit gap")
        if not isinstance(data.get("gaps"), list):
            errors.append("gaps must be an array")

    elif kind == "latex":
        if not data.get("sources"):
            errors.append("sources must list the delivered editable TeX files")
        build = data.get("build") or {}
        if data.get("status") == "success":
            if not nonempty(build.get("commands")):
                errors.append("success claimed without build.commands")
            if not nonempty(data.get("compile_log")):
                errors.append("success claimed without compile_log")
        for i, fix in enumerate(data.get("fixes") or []):
            for key in ("file", "error_type", "root_cause", "fix"):
                if not nonempty(get(fix, key)):
                    warnings.append(f"fixes[{i}] missing {key}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--kind", required=True, choices=sorted(KINDS))
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--result", default="/app/output/result.json")
    parser.add_argument("--original", help="optional path to the untouched source text")
    parser.add_argument("--report", default="/app/work/audit.json")
    args = parser.parse_args()
    report = {"kind": args.kind, "result": args.result, "errors": [], "warnings": []}
    try:
        with open(args.result, encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception as exc:
        print(f"ERROR: cannot read valid result JSON: {exc}", file=sys.stderr)
        return 2
    if not isinstance(data, dict):
        report["errors"].append("result root must be an object")
        data = {}

    case = {}
    try:
        with open(args.case, encoding="utf-8") as handle:
            case = json.load(handle)
    except Exception:
        report["warnings"].append("case.json unavailable; contract comparison skipped")
    if case.get("case_id") is not None and data.get("case_id") != case.get("case_id"):
        report["errors"].append("case_id does not match /input/case.json")
    if data.get("status") not in STATUSES:
        report["errors"].append("status must be success, partial or failed")

    contract = case.get("output_contract")
    expected = list(contract) if isinstance(contract, dict) else contract if isinstance(contract, list) else []
    nested = data.get("output_contract")
    for key in expected:
        if not isinstance(key, str) or key.startswith("_"):
            continue
        if not ((isinstance(nested, dict) and key in nested) or key in data):
            report["errors"].append(f"output_contract field missing: {key}")
    for text in walk_strings(data):
        if re.fullmatch(r"\s*<[^<>\n]{1,100}>\s*", text):
            report["errors"].append(f"template placeholder left in result: {text}")

    original = None
    if args.original:
        try:
            with open(args.original, encoding="utf-8") as handle:
                original = handle.read()
        except Exception as exc:
            report["warnings"].append(f"could not read --original: {exc}")
    if not report["errors"] or data:
        audit_domain(args.kind, data, report, original)
    report["ok"] = not report["errors"]
    try:
        os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
        with open(args.report, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
    except Exception as exc:
        report["warnings"].append(f"could not save report: {exc}")
    print(json.dumps({"ok": report["ok"], "errors": report["errors"], "warnings": report["warnings"]}, ensure_ascii=False, indent=2))
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
