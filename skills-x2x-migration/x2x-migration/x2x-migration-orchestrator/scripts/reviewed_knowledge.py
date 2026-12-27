"""只读复核修复经验。候选、人工批注与正式验收互相隔离。"""
import governance as gov
import repair_context


def candidates(rounds, endpoints, proof):
    """Only unchanged samples with a demonstrable code and build change qualify."""
    failed, repairs = {}, {}
    for index, batch in enumerate(rounds):
        for pid, row in batch["outcomes"].items():
            if row["status"] != "PASS":
                repairs.pop(pid, None)
                if row["status"] == "FAIL":
                    failed[pid] = (index, row)
                else:
                    failed.pop(pid, None)
                continue
            if pid in repairs and any(row.get(key) != repairs[pid]["after"].get(key)
                                      for key in ("identity", "source", "build", "code", "oracle")):
                repairs.pop(pid)
            if pid not in failed:
                continue
            number, before = failed.pop(pid)
            if (not row.get("source") or any(before.get(k) != row.get(k) for k in ("identity", "source", "oracle"))
                    or repair_context.verified(before, row) is not True):
                continue
            repairs[pid] = dict(before=before, after=row, failureRound=number + 1, repairedRound=index + 1)
    result = []
    for pid, change in sorted(repairs.items()):
        final = rounds[-1]["outcomes"].get(pid, {})
        if not rounds[-1]["final"] or final.get("status") != "PASS":
            continue
        candidate = dict(pathId=pid, ends=endpoints, proof=proof, failureRound=change["failureRound"],
                         repairedRound=change["repairedRound"], source=final["source"],
                         conditions=final["identity"], issues=change["before"].get("differences", []))
        for key in ("before", "after"):
            candidate[key] = {k: change[key][k] for k in ("code", "build")}
        result.append(dict(candidate, candidateId=gov.digest(candidate), status="REVIEW_REQUIRED"))
    return result


def review(rule, file, base, ends, topics, *, active=None):
    """An explicit local endorsement bridges tasks without updating any shared store."""
    import assessment
    require = gov.require
    record = gov.read(file)
    require(set(record) == {"approved", "author", "reviewer", "candidateId", "appliesTo", "counterexamples",
                            "resolution", "topic", "reason"}, "incomplete experience review")
    for field in ("author", "reviewer", "candidateId", "appliesTo", "resolution", "reason", "topic"):
        gov.text(record[field], field)
    require(record["approved"] is True and record["author"].strip().casefold() != record["reviewer"].strip().casefold(),
            "independent experience approval required")
    examples = record["counterexamples"]
    require(isinstance(examples, list) and examples and all(gov.text(v, "counterexample") for v in examples),
            "experience needs counterexamples")
    require(record["topic"] in topics, "experience topic mismatch")
    require(("run" in rule) != ("profile" in rule), "select a single prior delivery")
    if "run" in rule:
        report = assessment.run((base / gov.text(rule["run"], "run")).resolve())
    else:
        profile = (base / gov.text(rule["profile"], "profile")).resolve()
        # Routing may already hold this project's exclusive controller lock.
        require(assessment.Context(profile).root != active, "experience requires a prior project")
        report = assessment.slices(profile)
    match = next((c for c in report["knowledgeCandidates"] if c["candidateId"] == record["candidateId"]), None)
    require(match and gov.same(match["ends"], ends), "stale or inapplicable experience")
    return dict(candidateId=match["candidateId"], proof=match["proof"], topic=record["topic"])
