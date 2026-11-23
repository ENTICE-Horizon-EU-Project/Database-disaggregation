# Incremental AMM/HYS source review

The review prepares source and capacity evidence without constructing or solving
an MRIO model. The active 68-activity collection, saved databases, GDX files and
source workbooks remain unchanged. HYS and SHI are deferred by the user; AMM is
the remaining integration candidate. Diagnostic HYS scenarios are retained as
hypothetical comparisons, not selected prices or production targets.

## Source versions checked on 23 November 2026

Within `Data collection/Raw data/ICCS`, the root AMM and HYS workbooks have no
populated production or recipe data. Their recent file dates are not evidence
of completed numerical inputs. The `eNextGen sources` copies contain physical
production observations but no populated recipes.

`02 Ammonia/Inventory_Manufacture of ammonia.xlsx` contains 56 monetary
observations in `Total production!K9:K64`, representing 52 unique countries.
The monetary series uses the workbook's 400 USD/t assumption. Netherlands,
Qatar, Saudi Arabia and Ukraine have conflicting repeated estimates; they are
not added or silently selected. Turkmenistan's native-region mapping is pending.
The global recipe has five populated rows, with total one, including fixed
and variable O&M that still require explicit mappings. `General info!D5`
incorrectly names electrolysis hydrogen; the filename association is explicit
and the metadata conflict remains recorded.

`05 Hydrogen via steam reforming/Inventory_Manufacture of hydrogen via steam
reforming.xlsx` contains 29 physical production observations in tonnes/year
and 26 country recipes. No monetary production series is populated. Recipe
units/basis require review: the template includes a euro/kg label, while the
four components look like cost shares. Their sums range from approximately
1.0000053 to 1.0021942; the source values are not normalized by the review.

The USGS [2023 nitrogen tables](https://www.usgs.gov/centers/national-minerals-information-center/nitrogen-statistics-and-information)
provide a primary-source check on several repeated AMM values. Table 12 is in
thousand tonnes of **nitrogen content**, not automatically NH3 mass. Some
workbook values coincide with that series. This is a source-basis concern,
not proof of lineage for every workbook row; do not apply the workbook price
without resolving the physical mass basis.

## Starting database and capacity result

Use the accepted pre-finalization `mario-sector-steps-v1` checkpoint. The saved
144-sector model-ready result is finalized, not a resumable split checkpoint.
Its precursor still has both historical NCM/NMC accounts. Their consolidation
must be retained in the eventual canonical result, without counting a second
battery activity.

For the known mapped observations, UBM has only about `3.47e-12 M USD` remaining
CHM output. AMM's known UBM subtotal is `622.16–702.56 M USD`, depending on the
unresolved Ukraine duplicate, before any source-basis correction. Other mapped
observed groups do not exceed residual independent output in the illustrative
1.8 and 2.13 USD/kg HYS scenarios. Missing observations are not treated as zero,
so these are necessary capacity checks only, not completed target reconciliation
or a full feasibility decision. Domestic/trade budgets are not certified.

AMM cannot be added in UBM simply by splitting its remaining CHM. Extending
that region requires reopening part of its existing chemical family, whose
total independently recorded output is about `6761.95 M USD`, and reviewing
the earlier allocations alongside AMM. No such reallocation has been made.

## Reproduce the review

The CLI takes explicit local paths and creates a new local report directory:

```bash
python scripts/review_amm_hys.py \
  --checkpoint /path/to/accepted-pre-finalization-checkpoint \
  --data-root /path/to/Data-split \
  --geography /path/to/gtap-to-model-regions.csv \
  --hys-valuation-scenario 1.8 --hys-valuation-scenario 2.13 \
  --output /path/to/new-local-review
```

The report records source hashes, all observations and formulas, recipe
components, duplicate envelopes, unresolved mappings and the exact X identity.
It checks only X against the checkpoint manifest and does not claim a full
checkpoint-integrity check. No solver, missing-output fill, production-input
preparation or shared publication is called. The independent unit tests in
`tests/test_extension_review.py` cover duplicate handling, missing coverage,
country aliases, unresolved countries and monetary conversion.
