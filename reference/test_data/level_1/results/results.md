# Model testing results

Updated 2026-11-08. Scored with score.py against our ground truth.

## Summary

| Model | Prompt | Claims | Avg Event F1 | Avg F1, Levels 2+ | Avg fully right | Total cost | Cost per claim |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Claude Opus 5.5 | p3 | 5 | 94% | – | 100% | $0.44 | $0.088 |
| GPT-6.1 Sol | p3 | 5 | 89% | – | 100% | $0.22 | $0.043 |

**Winning model so far:** Claude Opus 5.5 with p3 (average Event F1 94%). A tie goes to the cheaper model.

## Every claim

| Test case | Type | Level | Model | Prompt | Found % | Fully right % | Event F1 | Date acc. | Type acc. | Cost | Winner |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| auto_claim_01 | auto | 1 | Claude Opus 5.5 | p3 | 100% | 100% | 89% | 100% | 100% | $0.1215 | ✓ |
| auto_claim_01 | auto | 1 | GPT-6.1 Sol | p3 | 100% | 100% | 85% | 100% | 100% | $0.0630 |  |
| auto_claim_02 | auto | 1 | Claude Opus 5.5 | p3 | 100% | 100% | 92% | 100% | 100% | $0.1128 | ✓ |
| auto_claim_02 | auto | 1 | GPT-6.1 Sol | p3 | 100% | 100% | 85% | 100% | 100% | $0.0579 |  |
| auto_claim_05 | auto | 1 | Claude Opus 5.5 | p3 | 100% | 100% | 97% | 100% | 100% | $0.0804 | ✓ |
| auto_claim_05 | auto | 1 | GPT-6.1 Sol | p3 | 100% | 100% | 90% | 100% | 100% | $0.0369 |  |
| auto_claim_09 | auto | 1 | Claude Opus 5.5 | p3 | 100% | 100% | 100% | 100% | 100% | $0.0477 |  |
| auto_claim_09 | auto | 1 | GPT-6.1 Sol | p3 | 100% | 100% | 100% | 100% | 100% | $0.0185 | ✓ |
| auto_claim_10 | auto | 1 | Claude Opus 5.5 | p3 | 100% | 100% | 92% | 100% | 100% | $0.0778 | ✓ |
| auto_claim_10 | auto | 1 | GPT-6.1 Sol | p3 | 100% | 100% | 85% | 100% | 100% | $0.0393 |  |

Total spent on the team key: $0.73 across 11 calls.
