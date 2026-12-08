"""GTAP-style monetary flows with explicitly aggregated factor/extension symbols."""
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import tempfile

import numpy as np
import pandas as pd

from .flows import FlowSource, digest
from database_disaggregation.original_extensions import CO2_DEFINITION


TABLES = {
    'VDBA': ('VDBA.csv', ['COMM', 'AGENT', 'REG']),
    'VFOB': ('VFOB.csv', ['COMM', 'AGENT', 'SRC', 'DST']),
    'VAGG': ('VAGG.csv', ['FACTOR', 'AGENT', 'REG']),
    'EAGG': ('EAGG.csv', ['EXTENSION', 'AGENT', 'REG']),
    'XOUT': ('XOUT.csv', ['COMM', 'REG']),
}


def _sparse(frame, *, extension=False, chunk_size=128):
    """Yield bounded long-form batches, retaining every signed nonzero value."""
    for start in range(0, len(frame), chunk_size):
        block = frame.iloc[start:start+chunk_size]
        values = block.to_numpy(dtype=float)
        if not np.isfinite(values).all():
            raise ValueError('GTAP export requires finite matrix values.')
        rows, columns = np.nonzero(values)
        left = block.index.take(rows)
        right = block.columns.take(columns)
        if extension:
            data = {'ITEM': left, 'AGENT': right.get_level_values(-1),
                    'REG': right.get_level_values('Region')}
        else:
            data = {'COMM': left.get_level_values(-1), 'AGENT': right.get_level_values(-1),
                    'SRC': left.get_level_values('Region'), 'DST': right.get_level_values('Region')}
        yield pd.DataFrame({**data, 'VALUE': values[rows, columns]})


def _write_gdx(directory, sets, units, *, system_directory=None):
    try:
        import gams.transfer as gt
    except ImportError as exc:
        raise ImportError('GDX export needs gamsapi and an installed GAMS runtime; CSV export is available separately.') from exc
    container = gt.Container(**({'system_directory':str(system_directory)} if system_directory else {}))
    domains = {}
    for name, items in sets.items():
        records = ([[item, CO2_DEFINITION['definition'] if item == 'CO2' else ''] for item in items]
                   if name == 'ext' else items)
        domains[name] = container.addSet(name, records=records)
    aliases = {'COMM':'comm', 'AGENT':'agt', 'REG':'reg', 'SRC':'reg', 'DST':'reg',
               'FACTOR':'fac', 'EXTENSION':'ext'}
    for symbol, (filename, keys) in TABLES.items():
        key_types = {key:pd.CategoricalDtype(categories=sets[aliases[key]]) for key in keys}
        records = pd.read_csv(directory/filename, dtype=key_types,
                              keep_default_na=False, float_precision='round_trip')
        description = 'Direct extension totals; CO2 combines available combustion and production/process components.' if symbol == 'EAGG' else ''
        container.addParameter(symbol, domain=[domains[aliases[key]] for key in keys], records=records,
                               description=description)
    unit_set = container.addSet('unit', records=list(dict.fromkeys(units['Unit'])))
    for kind, domain in [('Sector','comm'), ('Factor of production','fac'), ('Satellite account','ext')]:
        records = units.loc[units['Type'] == kind, ['Item', 'Unit']]
        container.addSet(domain+'_unit', domain=[domains[domain], unit_set], records=records)
    if not container.isValid():
        raise ValueError('Invalid GTAP GDX symbol domains.')
    container.write(directory/'database.gdx', compress=True)


def export_gtap(database, directory, *, formats=('csv', 'gdx'), environmental=None, system_directory=None):
    """Export saved or in-memory IOT flows as a new, atomic exchange package.

    VDBA/DOM represents within-model-region flows and VFOB represents flows
    between model regions. VAGG/EAGG retain aggregate factors/extensions at
    producing region and user, including final-demand users through VY/EY.
    XOUT preserves the independently saved output. No solver is invoked.
    """
    formats = (formats,) if isinstance(formats, str) else tuple(formats)
    if not formats or set(formats) - {'csv', 'gdx'}:
        raise ValueError('formats must contain csv and/or gdx.')
    source = database if isinstance(database, FlowSource) else FlowSource(database)
    directory = Path(directory).expanduser().resolve()
    if directory.exists():
        raise FileExistsError(f'Use a new export directory: {directory}')
    frames = {name:source.read(name) for name in ('Z','Y','V','VY','E','EY','X')}
    if environmental is not None:
        if not environmental.emissions.index.equals(frames['E'].index) or not environmental.emissions.columns.equals(frames['E'].columns):
            raise ValueError('Recalculated extensions do not match the database axes.')
        frames['E'] = environmental.emissions
        if environmental.final_demand is not None:
            if (not environmental.final_demand.index.equals(frames['EY'].index)
                    or not environmental.final_demand.columns.equals(frames['EY'].columns)):
                raise ValueError('Reconstructed EY does not match the database axes.')
            frames['EY'] = environmental.final_demand
    z, y, x = frames['Z'], frames['Y'], frames['X']
    if not z.index.equals(z.columns) or not y.index.equals(z.index) or not x.index.equals(z.index):
        raise ValueError('Z, Y and independent X must share the sector axis.')
    if x.shape[1] != 1 or not np.isfinite(x.to_numpy()).all() or (x.to_numpy() < 0).any():
        raise ValueError('Independent output must have one finite nonnegative column.')
    for name, columns in [('V',z.columns), ('E',z.columns), ('VY',y.columns), ('EY',y.columns)]:
        if not frames[name].columns.equals(columns) or not frames[name].index.is_unique:
            raise ValueError(f'Invalid {name} matrix axes.')
    if not frames['V'].index.equals(frames['VY'].index) or not frames['E'].index.equals(frames['EY'].index):
        raise ValueError('V/VY and E/EY must use matching account axes.')
    sets = dict(comm=list(z.index.get_level_values(-1).unique()),
                reg=list(z.index.get_level_values('Region').unique()),
                fd=list(y.columns.get_level_values(-1).unique()),
                fac=list(frames['V'].index), ext=list(frames['E'].index))
    sets['agt'] = sets['comm'] + sets['fd']
    for name, items in sets.items():
        if any(not isinstance(v, str) or not v or len(v.encode('utf-8')) > 63 for v in items) or len(set(items)) != len(items):
            raise ValueError(f'Invalid, duplicate or overlapping labels in GTAP set {name}.')
        if len({v.casefold() for v in items}) != len(items):
            raise ValueError(f'Case-insensitive GAMS label collision in {name}.')
    if set(y.columns.get_level_values('Region')) != set(sets['reg']):
        raise ValueError('Final-demand and producing regions differ.')
    units = pd.DataFrame([dict(Type=kind, Item=item, Unit=str(frame.loc[item, 'unit']))
                          for kind, frame in source.units.items() for item in frame.index])
    for kind, domain in [('Sector','comm'), ('Factor of production','fac'), ('Satellite account','ext')]:
        if set(units.loc[units.Type == kind, 'Item']) != set(sets[domain]):
            raise ValueError(f'Units do not match {kind} labels.')
    directory.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f'.{directory.name}_', dir=directory.parent))
    try:
        for _, (filename, keys) in TABLES.items():
            pd.DataFrame(columns=keys+['VALUE']).to_csv(staging/filename, index=False)
        if 'csv' in formats:
            pd.DataFrame(columns=['VAR','COMM','AGENT','SRC','DST','VALUE']).to_csv(staging/'GSDFSRCxDST.csv', index=False)
        counts = {symbol:0 for symbol in TABLES}
        for name in ('Z','Y'):
            for records in _sparse(frames[name]):
                domestic = records['SRC'] == records['DST']
                for symbol, mask in [('VDBA',domestic), ('VFOB',~domestic)]:
                    selected = records.loc[mask].copy()
                    if symbol == 'VDBA':
                        selected = selected.rename(columns={'SRC':'REG'})
                    keys = TABLES[symbol][1]
                    selected[keys+['VALUE']].to_csv(staging/TABLES[symbol][0], mode='a', header=False, index=False)
                    counts[symbol] += len(selected)
                if 'csv' in formats:
                    records.insert(0, 'VAR', np.where(domestic, 'DOM', 'VFOB'))
                    records.to_csv(staging/'GSDFSRCxDST.csv', mode='a', header=False, index=False)
        for name, symbol, key in [('V','VAGG','FACTOR'), ('VY','VAGG','FACTOR'),
                                  ('E','EAGG','EXTENSION'), ('EY','EAGG','EXTENSION')]:
            for records in _sparse(frames[name], extension=True):
                records.rename(columns={'ITEM':key}).to_csv(staging/TABLES[symbol][0], mode='a', header=False, index=False)
                counts[symbol] += len(records)
        x_records = pd.DataFrame({'COMM':x.index.get_level_values(-1),
                                  'REG':x.index.get_level_values('Region'), 'VALUE':x.iloc[:,0].to_numpy()})
        x_records = x_records.loc[x_records.VALUE != 0]
        x_records.to_csv(staging/'XOUT.csv', index=False)
        counts['XOUT'] = len(x_records)
        units.to_csv(staging/'units.csv', index=False)
        (staging/'sets.json').write_text(json.dumps(sets, indent=2)+'\n')
        (staging/'emission_scope.json').write_text(json.dumps(CO2_DEFINITION, indent=2)+'\n')
        if environmental is not None:
            environmental.observations.to_csv(staging/'environmental_observations.csv', index=False)
            environmental.allocation.to_csv(staging/'environmental_allocation.csv', index=False)
            (staging/'environmental_report.json').write_text(json.dumps(environmental.report, indent=2, allow_nan=False)+'\n')
        if 'gdx' in formats:
            _write_gdx(staging, sets, units, system_directory=system_directory)
        if 'csv' not in formats:
            for filename, _ in TABLES.values():
                (staging/filename).unlink()
        manifest = dict(format='entice-gtap-aggregate-v1', created_at=datetime.now(timezone.utc).isoformat(),
            formats=list(formats), record_counts=counts, source=source.provenance(),
            symbols={k:keys for k,(_,keys) in TABLES.items()},
            domestic_scope='Within model region; aggregated regions include their internal bilateral flows.',
            factor_detail='Aggregated factor categories by producing region/user in VAGG.',
            extension_detail='Aggregated physical accounts by producing region/user in EAGG.',
            co2=CO2_DEFINITION,
            sector_status=dict(
                added_sectors=sorted(set(source.metadata.get('sector_parents', {})) & set(sets['comm'])),
                pending_sectors=sorted(set(source.metadata.get('sector_parents', {}))-set(sets['comm'])),
                pending_sector_treatment='Activities absent from this result remain in their original parent.'),
            environmental_status=environmental.report['status'] if environmental else 'pending' if 'E' in source.metadata.get('pending_recalculations', []) else 'as_supplied',
            pending_recalculations=source.metadata.get('pending_recalculations', []),
            independent_output=True,
            axes={name:dict(index_names=list(frame.index.names), column_names=list(frame.columns.names),
                           columns=[list(v) if isinstance(v,tuple) else v for v in frame.columns],
                           index=[list(v) if isinstance(v,tuple) else v for v in frame.index])
                  for name,frame in frames.items()},
            files={str(p.relative_to(staging)):digest(p) for p in sorted(staging.iterdir()) if p.is_file()})
        if environmental is not None:
            manifest['pending_recalculations'] = ['E'] if environmental.report['status'] == 'partial' else []
        (staging/'manifest.json').write_text(json.dumps(manifest, indent=2, allow_nan=False)+'\n')
        staging.rename(directory)
    except Exception:
        shutil.rmtree(staging)
        raise
    return directory


def read_gtap_export(directory, *, input_format='csv'):
    """Reload the aggregate exchange schema for numerical round-trip checks."""
    directory = Path(directory)
    manifest = json.loads((directory/'manifest.json').read_text())
    if manifest.get('format') != 'entice-gtap-aggregate-v1':
        raise ValueError('Unknown GTAP aggregate exchange schema.')
    for relative, expected in manifest['files'].items():
        path = directory/relative
        if not path.resolve().is_relative_to(directory.resolve()) or digest(path) != expected:
            raise ValueError(f'Export file changed: {relative}')
    if input_format not in manifest['formats']:
        raise ValueError('Requested format is absent from the export.')
    container = None
    if input_format == 'gdx':
        import gams.transfer as gt
        gdx_files = [relative for relative in manifest['files']
                     if Path(relative).suffix.lower() == '.gdx']
        if len(gdx_files) != 1:
            raise ValueError('The export manifest must identify exactly one GDX file.')
        container = gt.Container(directory/gdx_files[0])
    matrices = {}
    for name, axes in manifest['axes'].items():
        index = pd.MultiIndex.from_tuples(axes['index'], names=axes['index_names']) if len(axes['index_names']) > 1 else pd.Index(axes['index'], name=axes['index_names'][0])
        columns = pd.MultiIndex.from_tuples(axes['columns'], names=axes['column_names']) if len(axes['column_names']) > 1 else pd.Index(axes['columns'], name=axes['column_names'][0])
        matrices[name] = pd.DataFrame(0., index=index, columns=columns)
    for symbol, (filename, keys) in TABLES.items():
        if container is not None:
            records = container[symbol].records
            records = pd.DataFrame(columns=keys+['VALUE']) if records is None else records.set_axis(keys+['VALUE'], axis=1)
        else:
            records = pd.read_csv(directory/filename, dtype={k:str for k in keys},
                                  keep_default_na=False, float_precision='round_trip')
        if symbol == 'XOUT':
            index = pd.MultiIndex.from_arrays([records.REG, ['Sector']*len(records), records.COMM])
            matrices['X'].iloc[matrices['X'].index.get_indexer(index), 0] = records.VALUE.to_numpy()
            continue
        production = records.AGENT.isin(matrices['Z'].columns.get_level_values(-1))
        for mask, suffix in [(production, ''), (~production, 'Y')]:
            selected = records.loc[mask]
            if symbol in ('VDBA', 'VFOB'):
                name = 'Z' if not suffix else 'Y'
                src = selected.REG if symbol == 'VDBA' else selected.SRC
                dst = selected.REG if symbol == 'VDBA' else selected.DST
                index = pd.MultiIndex.from_arrays([src, ['Sector']*len(selected), selected.COMM])
            else:
                name = ('V' if symbol == 'VAGG' else 'E') + suffix
                dst = selected.REG
                index = pd.Index(selected.FACTOR if symbol == 'VAGG' else selected.EXTENSION)
            frame = matrices[name]
            level = frame.columns.get_level_values(1)[0]
            columns = pd.MultiIndex.from_arrays([dst, [level]*len(selected), selected.AGENT])
            rows = frame.index.get_indexer(index)
            cols = frame.columns.get_indexer(columns)
            if (rows < 0).any() or (cols < 0).any():
                raise ValueError(f'Out-of-domain records in {symbol}')
            frame.to_numpy()[rows, cols] = selected.VALUE.to_numpy()
    return matrices
