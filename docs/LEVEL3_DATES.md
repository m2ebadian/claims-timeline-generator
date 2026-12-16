# Level 3 ground-truth dates: repair dry run (2026-12-03)

*For issue #13. All numbers come from re-importing `reference/test_data` into temporary folders in this checkout; **`data/v1` was not modified** and no repaired key was committed.*

## Background

AO's Level 3 ground truth gives every event the same `Event Date` (the last document's date), while its own `Relative Expression` / `Anchor Date` columns imply other dates. Against the delivered keys Level 3 scores F1 19%; against keys repaired with `--repair-l3-dates` it scores F1 94% (from the issue/status draft, not re-measured here - see Blockers).

`--repair-l3-dates` reconstructs a date where it is provable: relative rows from `Anchor Date` minus `Relative Expression`, the rest from the "occurred on <date>" sentence in the source artifact. The derivation is written to `dependency_chain`. A row whose source is an image is left `event_date = null` with the `undated` flag, because the delivered date is known to be wrong and is not kept as a fallback.

## Reproducibility check (plain re-import)

`uv run python -m eval.import_ao_packets reference/test_data --out <temp> --force` gives **85/85 cases with identical JSON** to the current `data/v1`, including **25/25 Level 3 cases**. The only byte differences are line endings (see Caveat).

## Repaired dry run

`uv run python -m eval.import_ao_packets reference/test_data --out <temp> --repair-l3-dates --force`:

- 25 Level 3 cases, **178 events**
- **18 events keep their date**, **137 move to a different date**, **23 become undated**
- all 23 undated events are undated because **their source document is an image** and OCR is off in this checkout (`unrepaired: source is an image (needs OCR); left undated`); there are no Azure OCR keys in `.env` and `.cache/ocr` is empty
- all other 60 AO cases (Levels 2 and 4) are byte-for-byte unchanged apart from line endings

Examples from the dry run:

| Case | Event | Delivered date | Repaired date | Derivation |
|---|---|---|---|---|
| Level 3 Claim Packet 10 | loss | 2026-03-27 | 2026-03-15 | "occurred on" sentence |
| Level 3 Claim Packet 10 | other | 2026-03-27 | 2026-03-16 | "one week ago" from anchor |
| Level 3 Claim Packet 10 | repair | 2026-03-27 | 2026-03-17 | "one week ago" from anchor |
| Level 3 Claim Packet 10 | inspection | 2026-03-27 | 2026-03-21 | "one week ago" from anchor |
| Level 3 Claim Packet 10 | estimate | 2026-03-27 | 2026-03-24 | "two days ago" from anchor |
| Level 3 Claim Packet 6 | loss | 2026-03-08 | 2026-02-19 | "occurred on" sentence |
| Level 3 Claim Packet 6 | repair | 2026-03-08 | 2026-02-20 | "two days ago" from anchor |

## Repaired with OCR (2026-12-06)

The OCR cache (`.cache/ocr`) now holds every Level 3 image, so the repair can read them for $0, with no Azure keys:

```bash
TIMELINE_OCR=1 uv run python -m eval.import_ao_packets --repair-l3-dates --out <temp> --force
```

- **0 events stay undated** (23 without OCR). OCR changes exactly those 23 dates.
- The 60 Level 2 and Level 4 cases are identical to `data/v1` (JSON compared).

Saved Level 3 runs (25 cases, 178 key events) scored against these keys:

| Run | Keys | Recall | Precision | Date exact on matches |
|---|---|---|---|---|
| `today_b` | AO's delivered keys | 20% | 18% | - |
| `today_b` | repaired, OCR off | 96% | 85% | 170/170 |
| `today_b` | repaired, OCR on | **100%** | 89% | 178/178 |
| #61 (filing notes set aside) | repaired, OCR on | **100%** | **99%** | 178/178 |

(Pooled over events. `eval.compare_runs` averages per case, so its numbers differ slightly.)

With the OCR-on keys, nothing on Level 3 is missed. The 22 "misses" against the OCR-off keys were all key events left undated by the repair, which the model had found with a date ("Payment was issued on May 1, 2026"). The low Level 3 scores come from the delivered keys, not from the pipeline.

## Blockers before writing the keys

1. **AO confirmation.** Srikar must confirm that Level 3 event dates should follow the `Relative Expression` / `Anchor Date` columns instead of the delivered `Event Date`. Until then the repaired keys are a hypothesis, not ground truth.
2. ~~OCR for the 23 image-sourced events.~~ Done 2026-12-06: the OCR cache covers them (above). Run the import with `TIMELINE_OCR=1`.
3. ~~Saved Level 3 runs for the score check.~~ Done 2026-12-06: scores above.

## Caveat: line endings

The checked-out `data/v1/**/ground_truth.json` files are CRLF, while the importer writes LF on macOS. `.gitattributes` marks `data/v1/** -text`, so a `--force` import here would rewrite all 85 AO ground-truth files (line endings only) on top of the intended Level 3 changes. Decide whether to commit that churn, or normalize the importer's output to CRLF, before running the real import.

## Commands to finish (after AO confirms)

```bash
TIMELINE_OCR=1 uv run python -m eval.import_ao_packets reference/test_data --repair-l3-dates --force
git diff --stat data/v1        # expect only Level 3 ground_truth.json changes
uv run python -m unittest tests.test_import_ao_packets
# then score saved Level 3 runs:
uv run python -m eval.compare_runs <run_id> [...]
```

After that, update the Level 3 warning in `AGENTS.md` and the Level 3 note in `docs/FAILURE_MODES.md` to point at the repaired keys.
