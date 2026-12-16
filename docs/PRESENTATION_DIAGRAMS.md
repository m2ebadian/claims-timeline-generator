# Diagrams for the final presentation

Eight diagrams for the final presentation slides. Each one uses real data from our saved runs. Under each diagram, "What this shows" explains the picture, and "For Srikar" says what to check or know before presenting it.

- Example case: Auto Claim 7 (Level 1).
- Scores: run `today` (2026-11-29) and replay `replay_cc1a744` (2026-12-06). Both runs use all 106 cases, GPT-6.1 Sol and prompt `extract_v3`.
- The PNGs are in [`docs/diagrams/png/`](diagrams/png/). The page they come from is [`docs/diagrams/presentation_diagrams.html`](diagrams/presentation_diagrams.html). Open it in a browser to see all eight diagrams together.

## How the scores were measured

The pipeline ran on 106 test claim cases. Each case is a packet of synthetic claim documents (PDF, DOCX, CSV, TXT and images) with an answer key:

- Level 1: 10 auto claims, with answer keys that Mint wrote by hand.
- Levels 2-4: 90 packets from Auto-Owners, with AO's ground-truth CSVs converted to our format.
- Levels 5-6: 6 cases made by our team. AO hasn't sent cases for these levels yet.

Our scorer (`eval/score.py`) pairs each event in the pipeline's timeline with at most one event in the key, choosing the pairing with the best total match on type, date (within a few days) and summary. Scores are averages over the cases in each level. The 2026-12-06 run replayed the saved model answers (`--cache-only`). It cost $0, and every change in score comes from our code, not from the model.

- Recall: the share of the key's events that we found.
- Precision: the share of our events that are in the key.
- F1: one number that combines recall and precision.

---

## 1. Twelve mixed documents become one dated timeline

![Before and after: 12 documents become a timeline of 26 events](diagrams/png/1_before_after.png)

**What this shows.** The left side is the input: the 12 documents in one claim packet. They are in five file types, and one of them is a photo. The right side is the output: one timeline in date order. Each event has a date, a type, a short summary and the exact quotes from the documents it came from. The first paid run of this case made 12 model calls (one for each document), took 93 seconds and cost $0.06.

**For Srikar.**

- Use this as the opening slide. It explains the project before any technical detail.
- All six events come from the 2026-12-06 replay of Auto Claim 7. The answer key for this case lists every one of them, so the example is safe to show.
- The $0.06 and 93 s come from the first paid run of this case, with OCR on. Later replays reuse the saved answers and cost $0.

## 2. Every event can be traced back to the exact words in a document

![One payment event traced from the PDF to the timeline card](diagrams/png/2_one_event_traced.png)

**What this shows.** One event is followed from the document to the timeline card. The AI model finds the event and copies its quote. The code then checks that the quote is in the document, word for word, at the stated position. If the model invents a quote, the check finds it and the event is flagged. A second file (the adjuster's activity log) also records the same payment. The two are merged, so the card shows one event with two sources.

**For Srikar.**

- Evidence you can check is the main thing AO asked for. Put this slide right after the opening one.
- In the app, this is the Evidence tab. Clicking the event opens the payment summary with the quote highlighted. It makes a good live demo moment.
- The second source shows why merging matters: without it, the timeline would show this payment twice.

## 3. Six difficulty levels, from dates written out to dates that are missing

![The six difficulty levels with an example and the F1 score for each](diagrams/png/3_difficulty_levels.png)

**What this shows.** AO's test plan has six levels. Each step is harder for the model. At Level 1 the date is written next to the event. At Level 6 there is no date, and the correct answer is to say so. The cards are real lines from the test data: Auto Claim 7, Level 2 packet 1 (batch A), Level 3 packet 10, Level 4 packet 1, and our own Level 5 and 6 cases.

**For Srikar.**

- Level 3's 23% is a problem with AO's answer key, not with the pipeline. Diagram 6 explains why. Say this before anyone asks.
- We made the Level 5 and 6 cases ourselves (3 each) because AO hasn't sent its own. Present those scores as a first check only.
- Level 1 scores lower than Level 2 because Mint's Level 1 keys leave out small events (tow, EMS, calls) that we list. Recall on Level 1 is 100%. The data team has to decide on this (#21).

## 4. Precision went up on five levels in a week, and recall did not drop

![Precision for each level on 2026-11-29 and 2026-12-06](diagrams/png/4_score_progress.png)

**What this shows.** Each row is one level. The grey dot is precision on 2026-11-29, and the orange dot is precision on 2026-12-06. A higher precision means fewer extra or duplicate events. Recall stayed the same or went up on every level, so the merges did not lose real events. The model and the prompt did not change between the two runs, so the improvement comes only from our assembly code.

| Level | Precision | Recall | F1 |
|---|---|---|---|
| 1 | 57% → 63% | 100% → 100% | 72% → 77% |
| 2 | 86% → 97% | 100% → 100% | 92% → 98% |
| 3 | 20% → 23% | 24% → 24% | 22% → 23% |
| 4 | 77% → 83% | 95% → 95% | 85% → 88% |
| 5 | 75% → 86% | 75% → 83% | 74% → 84% |
| 6 | 100% → 100% | 71% → 71% | 80% → 80% |
| All 106 | 64% → 70% | 78% → 78% | 69% → 73% |

**For Srikar.**

- The improvements came from the merge rules in diagram 5 and the Level 5 contradiction check.
- Be honest about one result. On Mint's 5 Level 1 claims, a single prompt with every document scored F1 89% (GPT-6.1 Sol) and 94% (Claude Opus 5.5). The pipeline scored 74% on 2026-11-29. Both found every key event. The pipeline loses only on extra events. Its advantages are checked quotes, a lower cost for each document, and cases too large for one prompt. Decide whether to put this on a slide.
- Prompt v4 is not in these numbers. On Level 4 it lowered F1 from 89% to 84%, because it drops "Photos cataloged" events that AO's keys list (#7, #22).

## 5. Three documents describe one inspection, and the timeline shows it once

![Three copies of one inspection merged into one event, and the merge rules](diagrams/png/5_duplicate_merging.png)

**What this shows.** Claim packets repeat themselves. The estimate, the insured's texts and the adjuster's log all record the June 8 inspection. The model reads one document at a time, so it finds the inspection three times. Our rules join the three copies into one event and keep all three quotes, so nothing is lost. The rules are strict. If the types, dates or amounts differ, or if a contradiction is flagged, the events stay separate. In Auto Claim 7 the model finds 32 events, and 26 are left after merging.

**For Srikar.**

- Recall stayed the same after every rule in the table, so no real event was lost. Each rule was measured on saved runs for $0 before it was kept.
- Every merge is listed in `assembly_report.json`, so a reviewer can check or undo any of them.
- Each row was measured when that rule was added, so you can't add the effects together.

## 6. Level 3 scores low because AO's key puts every event on one date

![Level 3 packet 10: AO's key dates versus the repaired dates](diagrams/png/6_level3_keys.png)

**What this shows.** AO's Level 3 key gives every event in a packet the same date: the date of the last document. But AO's own columns in that key say "two days ago" or "one week ago" from a stated anchor date. When we use those columns, the five events in packet 10 spread out over ten days, as the story in the documents says. Scored against the repaired keys, the pipeline finds all 178 Level 3 events with the correct date: recall goes from 20% to 100%, and precision from 18% to 89% (99% with filing notes set aside). These numbers are pooled over the 25 AO Level 3 cases, run `today_b`, with OCR on. Details: [`docs/LEVEL3_DATES.md`](LEVEL3_DATES.md).

**For Srikar.**

- We need AO to confirm that the relative columns are correct (#13). Until AO confirms, the repaired keys are our reading, not ground truth. `data/v1` still holds AO's original keys.
- On the slide, show both numbers and say that the repair is waiting on AO. Don't present 100% as final.
- When AO confirms, the repair is one $0 command, already written and tested.

## 7. Who built what

![Team members and their workstreams](diagrams/png/7_team.png)

**What this shows.** The team split the work into a frontend, two backend halves and a data team. The two backend halves meet at one shared format (the document text defined in SG-0), so both could work in parallel from the first day. The data team wrote the answer keys that every score here is measured against.

**For Srikar.**

- Please check the roles, especially Yernar's and the prompt owner's. They come from `docs/sub_goals.md` (v4.3). Put the prompt owner's real name in place of the GitHub handle.
- Use it as the closing slide, or next to the thank-you slide.

## 8. Accuracy, rule by rule, from 2026-11-29 to 2026-12-06

![Precision by level at the three dates the rules landed](diagrams/png/8_accuracy_progress.png)

**What this shows.** Each line is one level's precision, drawn at the three moments a batch of rules landed. The model and the prompt never changed, so every step is our own code. A flat stretch means nothing was measured for that level at that moment. Level 6 did not move at all. The dashed line is the average over all 106 cases, measured only at the two ends, so it is drawn straight.

Recall is 100% on Levels 1 and 2 throughout, and rises on Level 5 from 75% to 83%.

| When | What changed | Level | Precision | Recall |
|---|---|---|---|---|
| 2026-11-29 | Same-day loss events merged (`merge_same_day_losses`) | 1 | 53% → 57% | 100% |
| 2026-11-29 | Same-day inspection / estimate / decision / repair / payment merged (`merge_same_day_milestones`) | 1 | 57% → 61% | 100% |
| 2026-11-29 | the same rule | 2 | 86% → 96% | 100% |
| 2026-12-06 | Restatements merged (`merge_same_day_restatements`, #60) | 1 | 61% → 63% | 100% |
| 2026-12-06 | the same rule | 2 | 96% → 97% | 100% |
| 2026-12-06 | Filing notes set aside (`boilerplate`, #61) | 3 | 21% → 23% | 24% |
| 2026-12-06 | Undated restatements folded (`folding`, #66) | 4 | 77% → 83% | 95% |
| 2026-12-06 | Loss words work as date anchors (#65) | 5 | 75% → 86% | 75% → 83% |
| 2026-12-08 | Prompt v4 on 18 cases, rejected: on Level 4 it lost recall 96% → 87% | 1 | 61% → 66% | 100% |

The 2026-12-06 rows come from a $0 replay of the saved model answers, so they measure code and not the model.

**For Srikar.**

- Do not add the steps together. Each row was measured on the run before it, so the rows for one level chain, but Levels 3-5 were only re-measured on 2026-12-06.
- Level 3's 23% is AO's delivered key, not the pipeline (diagram 6). Against the repaired key Level 3 scores 100% recall and 99% precision. Say this before the question comes.
- Prompt v4 is the one row that went the wrong way: it gained on Level 1 and lost Level 4 events ("Photos cataloged"), which is why v3 is the default again. Details: `docs/FAILURE_MODES.md`, `docs/sub_goals.md`.

---

Sources: `runs/output/level_1/replay_cc1a744/Auto Claim 7/`, `runs/eval/compare_today_vs_proto_mil.md`, `runs/eval/compare_replay_backend_vs_replay_cc1a744.md`, `docs/LEVEL3_DATES.md`, `docs/sub_goals.md`, `AGENTS.md`. The `runs/` folder is gitignored, so those reports are only on Hitesh's machine.

The score sheet (`diagrams/presentation_diagrams.html`) holds the same figures as diagrams 4 and 8; edit the numbers there and in this file together. The PNGs in `diagrams/png/` were rendered from that page.
