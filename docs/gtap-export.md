# GTAP exchange and environmental allocation

The post-processing stage reads a solved MARIO database, an explicit workflow
export or a sequential checkpoint. It writes a new directory with CSV tables,
`database.gdx`, sets, units, source hashes and an exchange manifest. Saved
independent output X, signed monetary flows and final-demand accounts survive
the exchange. This stage can run after assembly or directly on a saved result.

```python
from database_disaggregation import workflow

# Add an exchange package to an ordinary pipeline export.
workflow.export_database(result, 'build/case/database',
                         inputs=prepared.workbook, gtap_formats=('csv', 'gdx'))

# Export an existing checkpoint without solving again.
workflow.export_gtap('path/to/checkpoint', 'build/case/gtap', formats=('csv', 'gdx'))
```

Install the `export` extra for CSV and the `gdx` extra for GDX. GDX also requires
a GAMS runtime. The writer uses GAMS Transfer and declares the full domain sets,
so omitted numerical records represent zero within those domains. The bundle's
manifest lists environmental coverage separately from the sparse numbers.

| Symbol / CSV | Dimensions | Meaning |
| --- | --- | --- |
| `VDBA` | COMM, AGENT, REG | Within-model-region Z and Y flows |
| `VFOB` | COMM, AGENT, SRC, DST | Between-model-region Z and Y flows |
| `VAGG` | FACTOR, AGENT, REG | V and VY in their available factor categories |
| `EAGG` | EXTENSION, AGENT, REG | E and EY in their available physical accounts |
| `XOUT` | COMM, REG | Independently saved output X |

`AGENT` contains production sectors and final-demand users. The CSV bundle also
includes `GSDFSRCxDST.csv`, using the delivered GTAP monetary layout
`VAR,COMM,AGENT,SRC,DST,VALUE`, with DOM and VFOB records. A model region that
combines countries includes their internal trade in VDBA/DOM. `VAGG` and `EAGG`
provide the producing-region/user totals for Maksym's subsequent split of the
factor, input-origin and fuel dimensions. Units are stored in `units.csv` and
the GDX unit mapping sets. The reduced schema is identified by
`entice-gtap-aggregate-v1` and can be reloaded with `read_gtap_export`.

## Environmental allocation

`workflow.recalculate_extensions(result, original_baseline, observations, ...)`
rebuilds E from the original pre-split GTAP budgets. Supply the complete mapping
of child sectors to original parents through `parents=` or the saved checkpoint
state. A regional aggregation can be supplied through `geography=`. Repeating
the operation against the same original baseline gives the same allocation.

The observation table has `Region`, `Sector`, `Account`, `Quantity`, `Unit`,
`Kind` and `Source` columns. `Kind=total` supplies physical releases, while
`Kind=coefficient` supplies physical units per database output unit, such as
M ton per M USD. Units must match the database. Each region/child/account has
one observation, with documented nonoverlapping components already combined.
Explicit zero measurements are accepted. Missing observations retain their
mass in the residual parent, and their child zero denotes unallocated coverage.

For each region, account and original parent, the residual equals the original
GTAP total minus accepted child observations. All other sectors retain their
baseline totals. EY is carried through with the household/final-demand data.
The allocator checks reaggregation across every parent and every account.

An observation sum above the parent budget raises by default.
`conflicts='retain_parent'` retains the entire affected family/account budget in
the residual parent and records the rejected child observations and their
original quantities. The report marks such a result partial. A partial result
retains `E` in `pending_recalculations`. Observations, allocation budgets and
coverage are saved beside the exchange, so unresolved cells are reviewable.

```python
environmental = workflow.recalculate_extensions(
    result, original_baseline, 'observations.csv', parents=parents,
    conflicts='retain_parent',
)
workflow.export_database(result, 'build/case/database', environmental=environmental,
                         gtap_formats=('csv', 'gdx'))
```

The command supports the collected ENTICE sources and verifies both exchange
formats when requested.

```bash
python scripts/export_gtap.py '/path/to/saved/result' 'build/gtap' \
  --baseline '/path/to/GTAP/Cache' \
  --geography data/geographies/gtap13.json \
  --data-root '/path/to/Data split' \
  --conflicts retain_parent --verify
```

Global template observations use explicit direct process and combustion gas
coefficients and observed external energy components per USD. Energy is converted
to Mtoe using 1 toe = 41.868 GJ. Components documented as internal, recovered or
autoproduced stay in the source review, with their mass retained in the parent. The adapter records regional profiles, unknown units,
physical functional units and CO2-equivalent indicators for further review.
The source audit preserves file hashes and row references.

For historical cement and barley sources, add `--historical-usd-factor 1.2239`
to opt into constant real monetary intensity from 2017 to 2023. The factor
comes from the supplied templates' USD deflator. Cement uses EMQO output-based
releases divided by matching 2017 OUTV. Barley uses crop-residue N2O in kg,
derived from physical production and its kg N2O/t intensity, divided by 2017
barley monetary output. Country observations are pooled within each selected
model region and applied to its solved child output. This is a historical
technology proxy, recorded in every observation and in the report. The cereal
CO2-equivalent indicator stays in source evidence. Conversion to individual
physical gases requires its composition and GWP convention.

For externally harmonized observations, use `--observations observations.csv`.
Overlapping records across adapters are rejected, so each coordinate has an
explicit source selection. Files are written through a temporary directory and
published together only after the requested writers succeed. Existing exchange
directories require a new destination.

Energy conversions follow the
[IEA unit converter](https://www.iea.org/data-and-statistics/data-tools/unit-converter).
GAMS symbol and domain details follow the
[GAMS Transfer documentation](https://www.gams.com/latest/docs/API_PY_GAMSTRANSFER.html).
