# Developer-made Level 5 and 6 test cases

Made by `build_level5_6.py` so contradiction and gap handling can be measured before AO sends Levels 5-6. **Not AO data**: every answer key's `origin` says so. Data team: please review.

## Level 5 Dev Case 1 (`data/v1/level_5_dev`, Personal Auto)

- loss date: FNOL says September 8, police report says September 7
- estimate amount: estimate says $2,400.00, adjuster log says $2,650.00
- the tow is restated in two documents (a duplicate, not a conflict)

## Level 5 Dev Case 2 (`data/v1/level_5_dev`, Homeowners)

- inspection date: adjuster notes say October 14, the insured's email says October 16
- irrelevant detail: a neighbour's unrelated fence repair in the email

## Level 5 Dev Case 3 (`data/v1/level_5_dev`, Commercial Property / TPP)

- payment amount: payment letter says $9,800.00, ledger says $8,900.00 (transposed digits)
- relative date: 'two days after the storm'

## Level 6 Dev Case 1 (`data/v1/level_6_dev`, Personal Auto)

- payment with no estimate anywhere in the case (gap)
- repair completion with no date at all (undated)
- a referenced inspection report that is not in the packet (missing document)

## Level 6 Dev Case 2 (`data/v1/level_6_dev`, Homeowners)

- a payment with no estimate (gap)
- month-only date: 'in March 2026' (month precision)
- letter with no date of its own (missing artifact date)

## Level 6 Dev Case 3 (`data/v1/level_6_dev`, Commercial Auto)

- relative date with a missing anchor: 'three days after the inspection' but no inspection is recorded
- an estimate exists, so the payment is not a gap
