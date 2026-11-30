"""Run the D2.8 monetary split from the prepared release inventories."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.request import urlopen
from zipfile import ZipFile

from fill_exiobase import fill_exiobase

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
INVENTORY_FILES = (
    'add_sectors.xlsx', 'exiobase-concordance.json', 'exiobase-profiles.json',
    'geography.json', 'policy.json', 'trade_sources.csv',
)


def download_inventories(doi, work):
    match = re.fullmatch(r'(?:https://doi\.org/)?10\.5281/zenodo\.(\d+)', doi)
    if not match:
        raise ValueError('Use a version DOI of the form 10.5281/zenodo.<record number>.')
    url = (f'https://zenodo.org/api/records/{match[1]}/files/'
           'ENTICE_D2.8_MARIO_sector_data.zip/content')
    archive = work/'ENTICE_D2.8_MARIO_sector_data.zip'
    with urlopen(url, timeout=120) as response, archive.open('xb') as target:
        shutil.copyfileobj(response, target)
    directory = work/'inventory-inputs'
    directory.mkdir()
    with ZipFile(archive) as package:
        for name in INVENTORY_FILES:
            with package.open(f'inventory-inputs/{name}') as source, (directory/name).open('xb') as target:
                shutil.copyfileobj(source, target)
    return directory


def parse_gtap(source, independent_output, cache):
    """Read the licensed Purdue CSVs and match the units of the compact MARIO cache."""
    import mario
    import pandas as pd

    def factor(row):
        name = row.upper()
        family = name.split('_', 1)[0]
        if family == 'VAAD':
            endowment = name.removeprefix('VAAD_REG_')
            if endowment in {'CAPITAL', 'LAND', 'NATLRES'}:
                return 'Capital'
            if endowment in {'AG_OTHLOWSK','CLERKS','OFF_MGR_PROS','SERVICE_SHOP','TECH_ASPROS'}:
                return 'Labor'
        if family == 'ITTM':
            return 'TTM'
        if family in {'MTAX','ITAX','DTAX','ETAX','PTAX','VTAX'}:
            return 'Tax'
        raise ValueError(f'Unknown GTAP factor: {row}')

    def physical(row):
        if row.startswith('ENE_'):
            return 'energy'
        if row.startswith(('EMI_', 'E_P_')):
            return row[4:].split('_', 1)[0]
        raise ValueError(f'Unknown GTAP extension: {row}')

    db = mario.parse_gtap(str(source), table='IOT', variant='power', layout='MRIO',
                          input_format='csv', year=2023)
    groups = {}
    for level, rule, count in [('Factor of production', factor, 4), ('Satellite account', physical, 38)]:
        rows = db.get_index(level)
        mapping = pd.DataFrame({'Aggregation': [rule(row) for row in rows]}, index=rows)
        if mapping.Aggregation.nunique() != count:
            raise ValueError(f'Unexpected GTAP {level} coverage.')
        groups[level] = mapping
    db = db.aggregate(groups, levels=list(groups), drop=[], calc_all=False,
                      zero_output_epsilon=None, inplace=False)
    x = pd.read_parquet(independent_output)
    axis = db.query('Z').index
    if x.shape != (len(axis), 1) or not x.index.is_unique or set(x.index) != set(axis):
        raise ValueError('Use the independent output file for this GTAP benchmark.')
    db.set_block('X', x.reindex(axis), scenario='baseline')
    db.to_parquet(path=cache, flows=True, coefficients=False, include_meta=True)
    return cache/'flows'


def prepare_run(inventories, native, work, cache, coefficients):
    import pandas as pd
    from database_disaggregation.core.baseline import load_baseline
    from database_disaggregation.core.geography import Geography, aggregate_frame
    from mario.ops.add_sector_steps import validate_plan

    prepared = work/'prepared'
    workbook = prepared/'add_sectors.xlsx'
    count = fill_exiobase(inventories, native, cache, workbook, coefficients)
    geography = Geography.read(inventories/'geography.json')
    db = load_baseline(native, 'mario_parquet', geography=geography)
    x = aggregate_frame(pd.read_parquet(native/'X.parquet'), geography).reindex(db.query('Z').index)
    if x.shape != (75*76, 1) or x.isna().any().any():
        raise ValueError('The benchmark output is incompatible with the D2.8 workbook.')
    db.set_block('X', x, scenario='baseline')
    db.read_add_sectors_excel(workbook, read_inventories=True, split=True)
    payload = db.add_sectors_workbook
    validate_plan(payload, db.get_index('Sector'))
    if payload.master_sheet['Sector'].nunique() != 70:
        raise ValueError('Expected all 70 D2.8 additions.')
    db.to_parquet(path=prepared/'baseline', flows=True, coefficients=False, include_meta=True)
    print(f'{count} EXIOBASE profiles filled. MARIO loaded all 70 sector additions.', flush=True)
    return prepared


def solve(prepared, inventories, work, sectors):
    command = [
        sys.executable, str(REPO/'scripts/run_sequential_model.py'),
        '--prepared', str(prepared), '--output', str(work/'model'),
        '--use-saved-output',
        '--options', str(HERE/'model-options.json'), '--solver-options', str(HERE/'solver-options.json'),
        '--trade-audit', str(inventories/'trade_sources.csv'), '--policy', str(inventories/'policy.json'),
    ]
    if sectors:
        command.extend(['--sectors', *sectors])
    subprocess.run(command, check=True)
    progress = json.loads((work/'model/sequential-run.json').read_text())
    if progress['failed_sectors'] or len(progress['accepted_sectors']) != (len(sectors) if sectors else 70):
        raise RuntimeError('The solve is incomplete. See model/sequential-run.json.')
    print(progress['last_checkpoint'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--inventories', type=Path, help='Extracted inventory-inputs directory')
    source.add_argument('--zenodo-doi', help='Version DOI of the D2.8 archive after deposit')
    baseline = parser.add_mutually_exclusive_group(required=True)
    baseline.add_argument('--native-flows', type=Path, help='Local 163-region compact MARIO flows directory')
    baseline.add_argument('--gtap-csv', type=Path, help='Directory with the licensed GTAP-Power v12a CSVs')
    parser.add_argument('--native-output', type=Path, help='Independent X.parquet for --gtap-csv')
    parser.add_argument('--work', type=Path, required=True, help='New local directory for this run')
    parser.add_argument('--exiobase-cache', type=Path, required=True)
    parser.add_argument('--coefficients', type=Path, help='Reuse a local coefficient CSV')
    parser.add_argument('--prepare-only', action='store_true', help='Prepare and validate the workbook with MARIO')
    parser.add_argument('--sectors', nargs='+', help='Optional pilot using selected complete steps')
    args = parser.parse_args()
    if args.gtap_csv and args.native_output is None:
        parser.error('--gtap-csv requires --native-output')
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=False)
    inventories = args.inventories or download_inventories(args.zenodo_doi, work)
    for name in INVENTORY_FILES:
        if not (inventories/name).is_file():
            raise FileNotFoundError(inventories/name)
    sys.path.insert(0, str(REPO/'src'))
    os.environ['PYTHONPATH'] = os.pathsep.join(
        [str(REPO/'src'), *filter(None, os.environ.get('PYTHONPATH', '').split(os.pathsep))]
    )
    native = args.native_flows or parse_gtap(args.gtap_csv, args.native_output, work/'gtap-cache')
    prepared = prepare_run(inventories, native, work, args.exiobase_cache, args.coefficients)
    if not args.prepare_only:
        solve(prepared, inventories, work, args.sectors)


if __name__ == '__main__':
    main()
