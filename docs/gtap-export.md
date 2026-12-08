# GTAP exchange and environmental allocation

The post-processing stage reads a solved MARIO database, an explicit workflow
export or a sequential checkpoint. It writes a new directory with CSV tables,
`database.gdx`, sets, units, source hashes and an exchange manifest. Saved
independent output X, signed monetary flows and final-demand accounts survive
the exchange. This stage can run after assembly or directly on a saved result.
The GDX can be renamed for delivery by updating its entry in `manifest.json`
alongside the file. The reader locates the GDX through that manifest entry.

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

## CO2 supplied for subsequent disaggregation

The exchange contains one `CO2` account in million tonnes of CO2 for each
producing region and activity. Available combustion, production and process
components are summed into that account. `emission_scope.json`, the exchange
manifest and the GDX explanatory text specify this convention. Maksym will
distinguish the components and reconstruct the detailed source/fuel allocation.

Collected child-sector amounts retain their reported coverage. The observation
table includes `ReportedComponents` and `EmissionCoverage`; missing component
information is recorded as unspecified. Cement's EMQO observation supplies an
output-based component with unverified combustion coverage. Its value is
delivered in the aggregate CO2 account, with that qualification in the audit.
Summing the available components preserves their reported quantity. Emission
coverage follows the source qualification recorded for each technology.

## Environmental allocation

`workflow.recalculate_extensions(result, original_baseline, observations, ...)`
rebuilds E from the original pre-split GTAP budgets. Supply the complete mapping
of child sectors to original parents through `parents=` or the saved checkpoint
state. A partial checkpoint's declared children are restricted to activities
present in its saved sector axis. Planned activities still in their parents are
listed in the exchange manifest and the allocation report.
`original_gtap=` reconstructs E and EY from the original CSV ZIP or
directory. It includes domestic output records (`COMM=QO`, `SRC=TOT`) and
endowment-driven records (`COMM=VA`, non-regional sources such as Land and
Capital). The source driver labels are aggregated into the physical account.
Every nonzero source record is assigned and physical totals are checked for
each account. Signed source values are retained and counted in the audit.
This recovery is necessary for the historical cache that omitted production
and process records. A regional aggregation can be supplied through `geography=`. Repeating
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
baseline totals. With `original_gtap`, EY is also reconstructed from the original
household/final-demand observations and delivered alongside E.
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
    original_gtap='/path/to/Original/2023_csv.zip',
    conflicts='retain_parent',
)
workflow.export_database(result, 'build/case/database', environmental=environmental,
                         gtap_formats=('csv', 'gdx'))
```

The command supports the collected ENTICE sources and verifies both exchange
formats when requested.
With `--data-root`, the original `Database/_GTAP Power 2023/Original/2023_csv.zip`
is selected automatically for complete E/EY recovery. `--original-gtap` can
select another explicit original CSV directory or ZIP.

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
The original emission drivers are described in the
[GTAP 12 complementary emissions documentation](https://www.gtap.agecon.purdue.edu/resources/res_display.asp?RecordID=7815).


## Saved canonical delivery and replacement

`scripts/export_saved_gdx.py --database PATH --output PATH/database_DATE_61reg-146sec.gdx --overwrite`
uses the GTAP aggregate schema by default. `--overwrite` replaces that exact
path after an exact seven-matrix GDX read-back; it does not add another delivery
filename. A MARIO diagnostic dump requires explicit `--schema mario`.
Identity consolidation uses this same GTAP default after rebuilding its dashboard.

For a database with pending E, `config/gtap-export.json` selects a complete,
verified original physical budget and the established source adapters. The
61-region baseline supplies the original sector axes; the 19 November export
supplies complete physical budgets, including production/process emissions.
Its catalogue maps every child back to its original parent. EAGG is collapsed
and checked against every original allocation budget; exact audited budgets
are restored to avoid inherited rounding. EY is retained unchanged. Global
physical totals are checked against the original GTAP source-mass audit. This
reuses the already verified source reconstruction without downloading the
original CSV ZIP. Source hashes and the recovery method remain in the audit.
The regional domain and original sector universe must match exactly.

Current collected coefficients are applied to the final saved X, with the
explicit historical USD factor 1.2239 and `retain_parent` conflict policy.
Pending E is never silently omitted from a canonical GTAP export. Monetary
flows, coefficients and the dashboard are not changed by this export stage.
The source database may still mark its stored E as pending: the rebuilt
physical accounts belong to the exchange and have their own coverage audit.
