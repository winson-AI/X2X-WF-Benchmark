"""Resolve pinned verification documents without sourcing commands from their text."""
from pathlib import Path
import re

import governance as gov


def bind(side, rule, documents, label):
    adapter = gov.text(rule["adapter"], f"{label} adapter")
    refs = rule["refs"]
    gov.require(isinstance(refs, list) and refs and all(isinstance(r, str) for r in refs)
                and len(set(refs)) == len(refs), f"invalid {label} knowledge refs")
    docs = []
    for ref in refs:
        matches = [d for d in documents if d["side"] in (side, "shared")
                   and d["side"] + ":" + d["id"] == ref and "verification" in d["stages"]
                   and (d.get("path") or d.get("deferred")) and d.get("sha256")]
        gov.require(len(matches) == 1, f"unresolved {label} knowledge: " + ref)
        doc, = matches
        record = dict(ref=ref, sha256=doc["sha256"])
        if doc.get("deferred"):
            gov.require(isinstance(doc["sha256"], str) and re.fullmatch("[0-9a-f]{64}", doc["sha256"]),
                        "invalid deferred knowledge digest")
        else:
            file = Path(doc["path"])
            gov.require(file.read_text(encoding="utf-8-sig").strip() and gov.sha(file) == doc["sha256"],
                        f"empty or changed {label} knowledge: " + ref)
            record["path"] = str(file)
        if doc.get("scope"):
            record["scope"] = doc["scope"]
        docs.append(record)
    return dict(adapter=adapter, documents=docs)
