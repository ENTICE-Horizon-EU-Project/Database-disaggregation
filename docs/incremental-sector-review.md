# Incremental AMM/HYS source review

The initial review prepared source and capacity evidence without constructing
or solving an MRIO model. The owner subsequently selected a monetary HYS proxy
and authorised an incremental HYS/AMM run. SHI remains deferred. The original
68-activity database remains unchanged. The historical 1.8/2.13 USD/kg HYS
diagnostics below are comparisons, not the valuation selected for this run.

## Authorised incremental preparation

`scripts/prepare_amm_hys.py` reads HYS MUSD from the Final inventory and AMM MUSD
from the completed `Raw data/ICCS/02 Ammonia` workbook. HYS transfers the HYE
unit-value proxy of 8,673.9 USD/t onto a rounded 62 Mt natural-gas-hydrogen
benchmark, then distributes the resulting 537,781.8 MUSD over the 29 reported
country weights. Unlisted countries receive no scenario allocation; their
missing values are not measured zeros. No further missing-country imputation
is added to that already distributed global HYS budget.

AMM conflicting country estimates are retained individually as inclusive soft
observations, with equal reliability split within each duplicate group, for
the existing geographic fit. They are never summed or silently selected.
The reported 400 USD/t monetary series is used as supplied; the unresolved
nitrogen/NH3 source-basis caveat remains explicit.

Cost components are interpreted as USD/USD shares. Natural gas maps to GAS,
electricity to ELE, variable O&M to business services OBS, capital/CAPEX to
Capital, fixed O&M/OPEX to Labor, and CO2 costs to Tax. These are modelling
assumptions, not observed component decompositions. All 26 HYS country columns
are read, including the adjacent columns after Denmark. The existing profile
projection resolves small nonunitary sums. Missing recipes use the existing
same-child donor rule. No emissions quantities are inferred from CO2 costs.

The standard joint residual-output cap retains completed sector allocations.
For this preparation, UBM AMM falls from approximately 691.85 MUSD to numerical
zero. In RUS, both new activities receive a factor of about 0.835094, reducing
HYS from 47,080.51 to 39,316.66 MUSD and AMM from 6,543.60 to 5,464.52 MUSD.
The resulting global scenario targets are approximately 530,017.95 MUSD HYS
and 87,833.68 MUSD AMM. Source workbook observations remain unchanged.

The two new profiles and their targets are appended to the exact historical
execution workbook. Original cell payloads are restored after serialization,
and all 69 historical input fingerprints must remain exact before resuming.
The solver uses the accepted checkpoint's mathematical definition and options.
New results must retain the existing NCM-to-NMC consolidation and final account
activation when producing a canonical release; the historical 69 accounts are
not reported as 69 distinct activities.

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

## Unlimited restart after the explicit stop

The owner authorised restarting both HYS and AMM without time limits. The
restart removes the Gurobi `TimeLimit` parameter entirely and passes
`--wall-limit-seconds 0` to the resource monitor. Zero explicitly disables its
elapsed-time stop; the existing memory and free-disk guards remain enabled.
`--no-time-limit` also removes the separate Gurobi row-trade reconciliation
limits. The model feasibility precheck remains disabled as in the accepted
checkpoint; its unused timeout does not participate in this run.
The model definition, input assumptions, solver method, numerical settings and
HYS-then-AMM order are unchanged. The restart uses a persistent repository
worktree and build directory, since the previous temporary run directory no
longer exists. Accepted historical matrices and all completed fingerprints
remain the starting point; no time-limited candidate is treated as accepted.

Resumed baseline copies contain only `flows/` and `metadata.json`. Published
replay archives stay in their original location rather than being recursively
duplicated as baseline inputs.
