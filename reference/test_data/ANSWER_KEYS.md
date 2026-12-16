# Answer keys in this folder

- `level_1/answer_keys/` (Mint Menakanit): hand-written answer keys for Level 1 auto claims 1-10 and
  for the five harder test cases in `level_1/test_cases/` (L1test-MINT-01 ... 05). They include
  excerpts, so `eval.make_cases_csv` pairs them with their claims and `eval.make_report` scores
  model replies against them (results so far: `level_1/results/results.md`). `eval.import_mint_keys`
  also converts them into `data/v1` (our schema), so pipeline runs are scored against them.
- `level_2/` ... `level_4/answer_keys/ao_converted/` (Mint Menakanit): AO's ground-truth CSVs
  converted to JSON, with `event_type` added from AO's event labels. AO's CSVs have no excerpts,
  so these keys can't be paired with claims automatically. The pipeline's own scoring uses
  `data/v1/<batch>/<case>/ground_truth.json` instead, imported from the same CSVs with our IDs
  (`eval.import_ao_packets`).
- `level_N/Packet X/Ground Truth/*.csv`: AO's originals, byte for byte.
