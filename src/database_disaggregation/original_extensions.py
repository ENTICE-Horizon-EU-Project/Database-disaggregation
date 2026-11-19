"""Recover aggregate direct extensions from the original GTAP CSV records."""
from contextlib import ExitStack
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from database_disaggregation.export.flows import FlowSource, digest


CO2_DEFINITION = {
    'account': 'CO2',
    'unit': 'M ton',
    'definition': 'Direct CO2 summed across all available combustion and production/process components.',
    'source_detail': 'Origin regions, input commodities and emission components are aggregated.',
    'collection_coverage': 'Collected amounts include the components reported by each source; an unspecified or partial breakdown remains documented in the observations.',
    'downstream_disaggregation': 'Maksym will distinguish combustion and production/process components and split the aggregated origin detail.',
}


def read_original_extensions(baseline, path, *, chunk_size=1_000_000):
    """Sum the original emissions/energy records into flat E and EY accounts.

    Domestic output/value-added records use COMM=QO/VA with non-regional source
    labels such as TOT or Land and are assigned to DST. Imports belong to the
    user at DST. Every physical source value
    must reach a production or final-demand coordinate. Duplicate input keys
    contribute additively, as in the native GTAP parser.
    """
    if chunk_size < 1:
        raise ValueError('chunk_size must be positive.')
    baseline = baseline if isinstance(baseline, FlowSource) else FlowSource(baseline)
    old_e, old_ey = baseline.read('E'), baseline.read('EY')
    if not old_e.index.equals(old_ey.index):
        raise ValueError('Baseline E and EY require matching physical accounts.')
    if not old_e.index.is_unique or not old_e.columns.is_unique or not old_ey.columns.is_unique:
        raise ValueError('Baseline physical account axes must be unique.')
    emissions = pd.DataFrame(0., index=old_e.index, columns=old_e.columns)
    final_demand = pd.DataFrame(0., index=old_ey.index, columns=old_ey.columns)
    regions = set(old_e.columns.get_level_values('Region'))
    users = set(old_e.columns.get_level_values(-1)) | set(old_ey.columns.get_level_values(-1))
    account_map = {str(a).casefold():a for a in old_e.index}
    if 'PM2' in old_e.index:
        account_map.update({'pm2_5':'PM2', 'pm2.5':'PM2'})
    path = Path(path).expanduser().resolve()
    source_files = {str(path):digest(path)} if path.is_file() else {}
    tables = {}
    source_totals = pd.Series(0., index=old_e.index)
    component_totals = pd.Series(0., index=old_e.index)
    with ExitStack() as stack:
        archive = stack.enter_context(ZipFile(path)) if path.suffix.lower() == '.zip' else None
        for filename in ('GSDFEMI.csv', 'GSDFNRG.csv'):
            if archive is not None:
                stream = stack.enter_context(archive.open(filename))
            else:
                table_path = path/filename
                source_files[str(table_path)] = digest(table_path)
                stream = stack.enter_context(table_path.open('rb'))
            columns = ['VAR', 'COMM', 'AGT', 'SRC', 'DST', 'VALUE']
            if filename == 'GSDFEMI.csv':
                columns.append('EM')
            record_count = 0
            negative_count = 0
            for records in pd.read_csv(stream, usecols=columns, chunksize=chunk_size,
                                       dtype={c:str for c in columns if c != 'VALUE'},
                                       keep_default_na=False):
                record_count += len(records)
                values = pd.to_numeric(records.VALUE).to_numpy(dtype=float)
                if not np.isfinite(values).all():
                    raise ValueError(f'Nonfinite source values in {filename}.')
                negative_count += int((values < 0).sum())
                accounts = (records.EM.str.casefold().map(account_map) if 'EM' in records
                            else pd.Series('energy', index=records.index))
                production = records.COMM.isin(['QO', 'VA']) & ~records.SRC.isin(regions)
                domestic = (records.VAR == 'DOM') & ((records.SRC == records.DST) | production)
                imported = (records.VAR == 'IMP') & records.SRC.isin(regions)
                valid = (domestic | imported) & records.DST.isin(regions) & records.AGT.isin(users) & accounts.isin(old_e.index)
                if ((~valid) & (values != 0)).any():
                    example = records.loc[(~valid) & (values != 0)].iloc[0].to_dict()
                    raise ValueError(f'Unassigned nonzero GTAP extension record in {filename}: {example}')
                selected = records.loc[valid, ['AGT', 'DST']].copy()
                selected['Account'] = accounts.loc[valid]
                selected['VALUE'] = values[valid]
                totals = selected.groupby('Account').VALUE.sum()
                source_totals = source_totals.add(totals, fill_value=0.)
                process = selected.loc[production.loc[valid]].groupby('Account').VALUE.sum()
                component_totals = component_totals.add(process, fill_value=0.)
                grouped = selected.groupby(['Account','DST','AGT'], sort=False).VALUE.sum().reset_index()
                for frame in (emissions, final_demand):
                    own = grouped.loc[grouped.AGT.isin(frame.columns.get_level_values(-1))]
                    level = frame.columns.get_level_values(1)[0]
                    coordinates = pd.MultiIndex.from_arrays([own.DST, [level]*len(own), own.AGT])
                    positions = frame.columns.get_indexer(coordinates)
                    if (positions < 0).any():
                        raise ValueError('Original GTAP extensions exceed the supplied region/user axes.')
                    np.add.at(frame.to_numpy(), (frame.index.get_indexer(own.Account), positions), own.VALUE.to_numpy())
            tables[filename] = {'records':record_count, 'signed_negative_records_preserved':negative_count}
    for account in emissions.index:
        expected_unit = 'M toe' if account == 'energy' else 'M ton'
        if baseline.units['Satellite account'].loc[account, 'unit'] != expected_unit:
            raise ValueError(f'Original GTAP {account} requires physical units {expected_unit}.')
    reconstructed = emissions.sum(axis=1) + final_demand.sum(axis=1)
    differences = reconstructed - source_totals.reindex(reconstructed.index, fill_value=0.)
    if not np.allclose(reconstructed, source_totals, atol=1e-8, rtol=1e-10):
        raise ArithmeticError('Original GTAP extension mass was lost during aggregation.')
    audit = dict(format='entice-original-gtap-extensions-v1', source_files=source_files, tables=tables,
        source_mass_by_account=source_totals.to_dict(),
        output_process_mass_by_account=component_totals.to_dict(),
        mass_balance_error_by_account=differences.to_dict(),
        recovered_production_mass_by_account=(emissions.sum(axis=1)-old_e.sum(axis=1)).to_dict(),
        recovered_final_demand_mass_by_account=(final_demand.sum(axis=1)-old_ey.sum(axis=1)).to_dict(),
        source_mass_preserved=True, co2=CO2_DEFINITION)
    return emissions, final_demand, audit
