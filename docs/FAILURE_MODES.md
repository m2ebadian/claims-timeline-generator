# Failure modes and known limits (draft for Touchpoint 4)

*Draft, 2026-11-29, for issue #26. Counts come from `uv run python -m eval.failure_log today_b`: all 106 cases, prompt `extract_v3`, OCR on, every assembly step on, no verification. Run it again after each change. The full examples are in `runs/eval/failures_today_b.md`.*

The pipeline almost never invents a quote: 0 excerpts are missing from their document. Most failures come from three sources. The model and the answer keys disagree on which events count. Level 3's keys carry wrong dates. A few event types get a different label from the one the keys use.

## Counts

| Failure | L1 (10) | L2 (32) | L3 (27) | L4 (31) | L5 (3) | L6 (3) | All (106) |
|---|---|---|---|---|---|---|---|
| Missed event | 0 | 1 | 151 | 17 | 3 | 3 | 175 |
| Wrong date (1-3 days off) | 0 | 0 | 10 | 12 | 1 | 0 | 23 |
| Wrong type (same day) | 10 | 1 | 2 | 37 | 0 | 0 | 50 |
| Extra event, dated | 86 | 10 | 146 | 16 | 2 | 0 | 260 |
| Extra event, undated | 19 | 9 | 39 | 81 | 1 | 0 | 149 |
| Evidence cites none of the key's documents | 6 | 0 | 2 | 0 | 0 | 0 | 8 |
| Quote not found in its document | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Bad duplicate merge (heuristic) | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Missed contradiction flag | 0 | 0 | 0 | 0 | 1 | 0 | 1 |
| Missed gap flag | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Level 3's missed and extra events are mostly one problem. AO's Level 3 key gives every event the last document's date, so a correctly dated event counts as one miss plus one extra. Against the repaired keys, Level 3 scores F1 94% (issue #13). With OCR on, the repair dates every key event, and Level 3 recall is 100% (PR #64, see "Update 2026-12-06" below).

## Failure modes

### 1. Events the answer keys leave out (409 extra events)

The pipeline lists events that the keys don't: police citations, single phone calls, emails, rental pickup and return, EMS transport. They are real events in the documents, not inventions. They lower precision most on Level 1 (66% with prompt v4). Issue #21 asks Mint to decide whether they belong.

Example: Auto Claim 1, "The rental vehicle was checked out to renter Jordan Ellis at 9:30 AM on September 9, 2026."

The 149 undated extras are mostly short restatements that the merge steps could not attach to a dated event. Example: Auto Claim 1, "Lansing Collision Center confirmed that repairs were completed." The dated repair event is also in the timeline. PRs #60, #61 and #66 remove many of these (see the update below).

### 2. Level 4 labels that differ from AO's (37 of 50 wrong types)

AO's Level 4 keys put three kinds of event in types that we call `other`:

| AO's label | AO's type | Our type | Cases |
|---|---|---|---|
| Photos cataloged | inspection | other | 21 |
| Coverage and documents reviewed | decision | other | 11 |
| Vendor work started | repair | other | 5 |

**Warning for prompt v4:** v4 says that photos being taken are not events (Mint's rule). If the model follows it on Level 4, "Photos cataloged" goes from a wrong type to a missed event. Issue #7 (v4 on Levels 2-4) must check Level 4 recall for this. Issue #22 (the label mapping) decides which side is right.

### 3. Payment authorized: payment or decision (Level 1, 3 cases)

Mint's keys call "Initial repair payment of $4,362.44 authorized" a payment. We call it a decision, because the money is approved, not yet issued. The taxonomy says "payment: money moved". Issue #22 can settle this too.

### 4. Level 4 "Insured requested status" (13 of 17 missed, 11 of 12 one day off)

AO's Level 4 keys date a status request from another document. The contact logs record the call on a different day ("Contacted claimant or insured on February 21, 2026; reviewed current status"). We match the call to the wrong day or miss it. This needs a closer look at one packet before any fix.

### 5. Other dates one to three days off (10 in Level 3, 1 in Level 4, 1 in Level 5)

Example: Level 3 Packet 8, key 2026-03-12, ours 2026-03-09 from "An adjuster inspection occurred two days ago." Most of these come from a document date that the key reads differently. Check them again against the repaired Level 3 keys before treating them as pipeline errors. Against the keys repaired with OCR on, every Level 3 date is exact (178 of 178, PR #64).

### 6. Evidence from a different document (8)

The event is right, but the quote comes from another document than the one the key lists, for example a contact log instead of the email. The quote is still in its document. The key lists only one acceptable source.

### 7. Contradictions between inspections (1 missed)

Level 5 Dev Case 2: two documents give different days for the kitchen inspection. The pipeline checks contradictions only for loss dates and same-day payment or estimate amounts, because two inspections a few days apart are often two real events (issue #14). On 2026-12-06 I looked for a safe rule and found none: 5 Level 3 pairs have the same shape (two inspections from different documents, a few days apart), and the key lists both as real events. So this miss stays until AO sends Level 5 cases that show a usable pattern (comment on issue #8).

### 8. The scorer hides dates one to three days off

The scorer counts a date 1-3 days off as "close", and a close date still counts as a match. So a wrong date can leave every score unchanged. Example: in L1test-MINT-03, a "vehicle inspection" anchor gave the estimate 08-17 instead of 08-19, and no score moved (PR #65). Read the "date exact" column, not only recall, after any change to dates.

## Known limits

- OCR on the free tier reads only the first 2 pages of a document. Later scanned pages stay `needs_ocr`, with a warning. No AO test document reaches this limit.
- Pictures inside Word documents are OCR'd only when OCR is on (issue #15). Their text goes after the document text, and with OCR off a warning says how many pictures weren't read.
- Level 3's answer keys give every event the last document's date. Level 3 date scores are wrong until AO confirms the repaired keys (`docs/LEVEL3_DATES.md`).
- Contradictions are checked only for loss dates 1-7 days apart and for the only two payments or estimates on a day. Other event types are not checked (issue #14).
- OCR is tested on typed images only, not on real handwriting (issue #9).
- Confidence scores come from rules, not from calibrated probabilities.
- Verification confirms that an event is in the documents, not that it is significant, so it removes no noise.
- Levels 5 and 6 are tested on 3 developer-made cases each. AO has not sent its cases yet (issue #8).
- Excel, JSON and email files are not read. No test data uses them.
- Business days count Monday to Friday only. Public holidays still count as business days, because the code doesn't know them (PR #58).
- A date written with no year takes the document's year. It moves back one year only when it lands more than 183 days after the document date (PR #59). A date with no year up to 183 days in the future is kept, so a wrong year in that window is not caught.
- Relative dates anchored to "the vehicle inspection" stay undated. That anchor picked a cancelled inspection in L1test-MINT-03 (PR #65).
- Some repeats still don't merge, because a looser wording test would also merge real pairs: "vehicle picked up" vs "vehicle released to the insured", and "discharged home" vs "discharged from the hospital" (PR #60).

## Update 2026-12-06

Changes since the counts above. Every figure comes from a $0 replay of the saved answers (no model calls). Recall is unchanged everywhere unless the table says so.

| PR | Change | Effect |
|---|---|---|
| #60 | Merges repeats that one loose link kept apart (EMS transport, witness statement, claim reported) | Level 1 precision 61% -> 63% (v3), 66% -> 68% (v4); Level 2 96% -> 97% |
| #61 | Sets aside filing notes that PDF line wraps split ("Documentation re / ceived and filed.") | 21 Level 3 events set aside; Level 3 precision 21% -> 23% |
| #64 | Level 3 keys repaired with OCR on (docs only, keys not changed yet) | Level 3 recall 100%, precision 99%, all 178 dates exact. The Level 3 "misses" come from the delivered keys, not the pipeline |
| #65 | "storm", "fire", "theft" and other loss words work as date anchors | Level 5 recall 75% -> 83%, precision 75% -> 86% |
| #66 | Folds undated restatements whose summary matches a dated event | 31 more folds, none lost; Level 4 precision 77% -> 83% (v3), 32% -> 37% (v4); Level 2 64% -> 67% (v4) |

Failure mode 1 (undated extras) gets smaller with #60, #61 and #66. Failure modes 5 and 7 are explained above. The other counts need a new `eval.failure_log` run once these PRs are merged.
