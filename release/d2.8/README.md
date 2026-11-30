# D2.8 EXIOBASE cost coefficients

This step downloads EXIOBASE 3.10.1 for 2023, checks the archive against the official SHA-256 and calculates cost coefficients locally. The calculation aggregates intermediate transactions, factor inputs and gross output using the activity mapping. It divides the aggregated inputs by gross output and maps each GTAP region to its EXIOBASE source region.

Use Python with NumPy and openpyxl. The download uses a MARIO release that supports EXIOBASE 3.10.1. Users can also place the official `IOT_2023_ixi.zip` in the cache before running the command. Supply the D2.8 EXIOBASE concordance workbook locally.

```sh
python release/d2.8/prepare_exiobase.py \
  --cache release/d2.8/local/exiobase \
  --mapping /path/to/EXIOBASE_maps.xlsx \
  --output release/d2.8/local/exiobase/coefficients.csv
```

The concordance uses activity names in column Q and their mapped codes in column U of `Sec_mut`. Columns F and G of `Reg` map GTAP regions to EXIOBASE regions. The output records the input code, activity code, GTAP region and coefficient. Keep the archive and output in your local working directory under the [EXIOBASE licence](https://zenodo.org/records/18937492/files/LICENSE.txt?download=1).

The accepted D2.8 workbook also uses supplementary factor and tax adjustments and the GTAP-based reconciliation. Exact reconstruction of that workbook requires those inputs under their applicable terms. The Zenodo deposit contains the resulting D2.8 sector and regional concordances. The EXIOBASE archive and derived coefficients are excluded from the deposit.
