from eval.score import days_apart


def as_list(source):
    if source is None:
        return []
    return source if isinstance(source, list) else [source]


def model_sources(model_event):
    ids = set(as_list(model_event.get("source")))
    for e in model_event.get("evidence") or []:
        if isinstance(e, dict) and e.get("artifact_id"):
            ids.add(e["artifact_id"])
    return ids


def key_sources(key_event):
    ids = [e["artifact_id"] for e in key_event.get("evidence", [])]
    return set(ids or as_list(key_event.get("source")))


def kendall_tau(pairs):
    concordant = discordant = 0
    for i in range(len(pairs)):
        for j in range(i + 1, len(pairs)):
            k1, m1 = pairs[i][0]["event_date"], pairs[i][1].get("event_date")
            k2, m2 = pairs[j][0]["event_date"], pairs[j][1].get("event_date")
            if not (k1 and k2 and m1 and m2) or k1 == k2 or m1 == m2:
                continue
            if (k1 < k2) == (m1 < m2):
                concordant += 1
            else:
                discordant += 1
    total = concordant + discordant
    return (concordant - discordant) / total if total else None


def flag_recall(s, flag):
    # of the answer key's events carrying `flag`, the share we matched AND flagged the same way.
    # None when the key has no such event (Levels 1-4 have none; Levels 5-6 seed them)
    flagged = [k for k in s["missed"] if flag in (k.get("flags") or [])]
    caught = 0
    for k, m in s["exact"] + s["other_type"] + s["close"]:
        if flag in (k.get("flags") or []):
            flagged.append(k)
            caught += flag in (m.get("flags") or [])
    return caught / len(flagged) if flagged else None


def metrics(s):
    pairs = s["exact"] + s["other_type"] + s["close"]
    matched = len(pairs)
    precision = matched / s["model_events"] if s["model_events"] else 0.0
    recall = matched / s["key_events"]
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    same_date = len(s["exact"]) + len(s["other_type"])
    gaps = [days_apart(m.get("event_date"), k["event_date"]) for k, m in s["close"]]
    within_1 = same_date + sum(1 for gap in gaps if gap is not None and gap <= 1)  # 0 days counts (not falsy)
    same_type = len(s["exact"]) + len(s["close"])
    evidence_ok = sum(1 for k, m in pairs if key_sources(k) & model_sources(m))

    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "date_acc": same_date / matched if matched else 0.0,
        "date_within_1": within_1 / matched if matched else 0.0,
        "order_tau": kendall_tau(pairs),
        "type_acc": same_type / matched if matched else 0.0,
        "evidence_acc": evidence_ok / matched if matched else 0.0,
        "hallucination": len(s["extra"]) / s["model_events"] if s["model_events"] else 0.0,
        "contradiction_recall": flag_recall(s, "contradiction"),
        "gap_recall": flag_recall(s, "gap"),
    }
