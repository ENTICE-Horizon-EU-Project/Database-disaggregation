# ENTICE D2.8 | Run from MARIO-readable sector data

The D2.8 workflow starts with the prepared `inventory-inputs` directory from the
Zenodo deposit and a local GTAP-Power v12a benchmark for 2023. The Excel workbook
includes the 70 additions, their parent assignments, prepared production and
bilateral trade targets and the cost profiles available for release. Use the
benchmark under the applicable terms.

## Code environment setup

Clone the `release/d2.8-exiobase` branch and work from the repository root. Use
Python 3.11–3.13 and Gurobi with a valid licence for the solve. The following
public MARIO and CVXLab revisions provide the sequential-split API used here.

```sh
git clone --branch release/d2.8-exiobase https://github.com/ENTICE-Horizon-EU-Project/Database-disaggregation.git
cd Database-disaggregation
python3 -m venv .venv
source .venv/bin/activate
python -m pip install \
  'cvxlab @ git+https://github.com/cvxlab/cvxlab.git@28b23edc58141f4d1198b8a7fa8d5dc1b40f5559' \
  'mariopy @ git+https://github.com/it-is-me-mario/MARIO.git@27c984123f8e2c0079e98859d299eb2988633ec7' \
  gurobipy
python -m pip install -e '.[analysis,reconcile]'
```

## Data preprocessing

D2.8 documents how the project compiled its partner submissions. The public
workflow reads the resulting Excel file directly and needs no access to the
project's raw collection folders. The workbook's `Master` identifies the cost
profiles whose coefficients are filled locally from EXIOBASE 3.10.1. The script
downloads the 2023 monetary industry-by-industry archive, verifies it, computes
the coefficients, maps the input codes and regions, and inserts the profiles
into a local copy. The workbook in the deposit keeps those profiles blank.
The [EXIOBASE release and licence](https://doi.org/10.5281/zenodo.18937492)
apply to the local download and derived coefficients.

Use `--inventories` to point to the extracted `inventory-inputs` directory.
After the deposit is published, `--zenodo-doi` can download the release archive
`ENTICE_D2.8_MARIO_sector_data.zip` by version DOI. The archive contains the
`inventory-inputs` directory at its root.

## Model setup and run

Supply either the compact 163-region MARIO flows directory or the original
licensed GTAP-Power CSV directory with its matching independent `X.parquet`
using `--gtap-csv` and `--native-output`. For the compact cache route, run:

```sh
python release/d2.8/run_d28.py \
  --inventories '/path/to/Zenodo/inventory-inputs' \
  --native-flows '/path/to/GTAP-Power-v12a/flows' \
  --exiobase-cache release/d2.8/local/exiobase \
  --work release/d2.8/local/run
```

Add `--prepare-only` to stop after MARIO has opened the completed local workbook
and validated the model inputs. For a solve, MARIO and CVXLab then apply the
intermediate steps recorded in the workbook. The runner reconciles the pending
bilateral targets with the current database before each solve.

The coefficients recalculated from the official archive can differ from the
Purdue-adjusted coefficients used in the accepted production workbook.
The release supplies a reproducible input path from the official sources.
Matching the archived production run requires the production inputs and
solver configuration described in D2.8.

## Post-processing

The runner prints the final MARIO checkpoint and saves the step report in
`model/sequential-run.json` under the working directory. Use the checkpoint to
analyse the disaggregated MRIO with the repository's
[workflow and dashboard tools](../../README.md#results-analysis).
The separate production export applies the supplementary physical observations
and GAMS export needed for the model-specific GDX files.
