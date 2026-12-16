import json
import re
import sys
from datetime import date
from difflib import SequenceMatcher


def load_events(path):
    with open(path) as f:
        text = f.read().strip()

    text = re.sub(r"^```(json)?|```$", "", text, flags=re.M).strip()
    data = json.loads(text)

    if isinstance(data, dict):
        if "events" in data:
            return data["events"]
        for value in data.values():
            if isinstance(value, list):
                return value
    return data


def days_apart(date1, date2):
    try:
        d1 = date.fromisoformat(date1)
        d2 = date.fromisoformat(date2)
    except (TypeError, ValueError):
        return None
    return abs((d1 - d2).days)


def similarity(key_event, model_event):
    a = key_event.get("summary", "").lower()
    b = model_event.get("summary", "").lower()
    return SequenceMatcher(None, a, b).ratio()


def same_type(key_event, model_event):
    model_type = (model_event.get("event_type") or "").lower()
    return model_type == key_event["event_type"]


def pair_up(candidates, matched_keys, used_models):
    # SG-7: one-to-one matching that maximises the total score (Hungarian assignment), so one
    # greedy early pick can't steal the only match another key event had
    from scipy.optimize import linear_sum_assignment

    candidates = [(score, k, m) for score, k, m in candidates if k not in matched_keys and m not in used_models]
    if not candidates:
        return
    keys = sorted({k for _, k, _ in candidates})
    models = sorted({m for _, _, m in candidates})
    row = {k: i for i, k in enumerate(keys)}
    col = {m: j for j, m in enumerate(models)}
    missing = -1e6  # a pair that isn't a candidate
    grid = [[missing] * len(models) for _ in keys]
    for score, k, m in candidates:
        grid[row[k]][col[m]] = max(grid[row[k]][col[m]], score)
    for i, j in zip(*linear_sum_assignment(grid, maximize=True)):
        if grid[i][j] > missing:
            matched_keys[keys[i]] = models[j]
            used_models.add(models[j])


def score(key, model):
    matched_keys = {}
    used_models = set()

    candidates = []
    for k, key_event in enumerate(key):
        for m, model_event in enumerate(model):
            # "no date" equal to "no date" is not a same-day match: undated key events go to the last pass
            if key_event["event_date"] is not None and model_event.get("event_date") == key_event["event_date"]:
                points = similarity(key_event, model_event)
                if same_type(key_event, model_event):
                    points += 0.3
                candidates.append((points, k, m))
    pair_up(candidates, matched_keys, used_models)
    same_day = dict(matched_keys)

    candidates = []
    for k, key_event in enumerate(key):
        if k in same_day:
            continue
        for m, model_event in enumerate(model):
            if m in used_models or not same_type(key_event, model_event):
                continue
            gap = days_apart(model_event.get("event_date"), key_event["event_date"])
            points = similarity(key_event, model_event)
            if gap is not None and gap <= 3 and points >= 0.35:
                candidates.append((points, k, m))
    pair_up(candidates, matched_keys, used_models)

    # an undated key event (AO's Level 5 contradictions and Level 6 gaps: "preserve both dates", "do not
    # invent a date") can't be compared by date, so it matches on type and wording alone, whatever date the
    # model gave. Last, and with a stricter bar, so it only takes model events no dated key event wanted
    candidates = []
    for k, key_event in enumerate(key):
        if k in matched_keys or key_event["event_date"] is not None:
            continue
        for m, model_event in enumerate(model):
            if m in used_models or not same_type(key_event, model_event):
                continue
            points = similarity(key_event, model_event)
            if points >= 0.5:
                candidates.append((points, k, m))
    pair_up(candidates, matched_keys, used_models)

    exact, other_type, close, missed = [], [], [], []
    for k, key_event in enumerate(key):
        if k not in matched_keys:
            missed.append(key_event)
            continue
        model_event = model[matched_keys[k]]
        if k not in same_day:
            close.append((key_event, model_event))
        elif same_type(key_event, model_event):
            exact.append((key_event, model_event))
        else:
            other_type.append((key_event, model_event))

    extra = [model[m] for m in range(len(model)) if m not in used_models]
    found = len(exact) + len(other_type) + len(close)

    return {
        "key_events": len(key),
        "model_events": len(model),
        "exact": exact,
        "other_type": other_type,
        "close": close,
        "missed": missed,
        "extra": extra,
        "found_pct": found / len(key),
        "fully_right_pct": len(exact) / len(key),
    }


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        raise SystemExit("usage: python -m eval.score <answer_key.json> <model_reply.json>")
    key = load_events(argv[0])
    model = load_events(argv[1])
    s = score(key, model)
    found = len(s["exact"]) + len(s["other_type"]) + len(s["close"])

    print(f"Answer key: {len(key)} events | Model: {len(model)} events\n")
    print(f"Found, right type and date: {len(s['exact'])}")
    print(f"Found, different type:      {len(s['other_type'])}")
    print(f"Found, wrong date:          {len(s['close'])}")
    print(f"Missed:                     {len(s['missed'])}")
    print(f"Extra (not in key):         {len(s['extra'])}")
    print(f"\nFound {found}/{len(key)} events ({found / len(key):.0%}), "
          f"{len(s['exact'])}/{len(key)} fully right ({len(s['exact']) / len(key):.0%})")

    if s["other_type"]:
        print("\nDifferent type (key vs model):")
        for k, m in s["other_type"]:
            print(f"  {k['event_date']}  {k['event_type']} vs {m.get('event_type')}  ({k['summary']})")
    if s["close"]:
        print("\nWrong date:")
        for k, m in s["close"]:
            print(f"  {k['event_type']:10} key {k['event_date']}  model {m.get('event_date')}  ({k['summary']})")
    if s["missed"]:
        print("\nMissed:")
        for k in s["missed"]:
            print(f"  {k['event_type']:10} {k['event_date']}  {k['summary']}")
    if s["extra"]:
        print("\nExtra:")
        for m in s["extra"]:
            print(f"  {m.get('event_type', '?'):10} {m.get('event_date')}  {m.get('summary', '')}")


if __name__ == "__main__":
    main()
