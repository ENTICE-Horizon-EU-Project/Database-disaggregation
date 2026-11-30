"""Restore the blank EXIOBASE cost profiles in a local copy of the D2.8 workbook."""

import argparse
from collections import defaultdict
import csv
from dataclasses import replace
from functools import lru_cache
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from inventory_workbook import master_rows, parts, replace_inventory, write_copy
from prepare_exiobase import prepare_exiobase

HERE = Path(__file__).resolve().parent
FIELDS = ('Quantity', 'Unit', 'Input', 'Item type', 'DB Item', 'DB Region', 'Change type')


def split_coefficients(path, codes, directory):
    grouped = defaultdict(list)
    with path.open(newline='') as source:
        rows = csv.reader(source)
        header = next(rows)
        if header != ['input', 'activity', 'region', 'coefficient']:
            raise ValueError('Expected the output of prepare_exiobase.py')
        for row in rows:
            code = row[1].upper()
            if code in codes:
                grouped[code].append(row)
    if codes - grouped.keys():
        raise ValueError(f'Missing EXIOBASE activities: {sorted(codes - grouped.keys())}')
    for code, rows in grouped.items():
        with (directory/f'{code}.csv').open('w', newline='') as target:
            writer = csv.writer(target)
            writer.writerow(header)
            writer.writerows(rows)


def source_profiles(code, sector, path, matching):
    from database_disaggregation.inventory.exioiot_to_inventory import (
        _build_factor_resolution, _build_sector_resolution, _load_target_cost_structure,
    )

    direct, clusters = _build_sector_resolution(matching[0])
    factors, factor_clusters = _build_factor_resolution(matching[1])
    for alias in (code.lower(), sector.lower()):
        direct[alias] = sector
        clusters.pop(alias, None)
    return _load_target_cost_structure(path, code.lower(), direct, clusters, factors, factor_clusters)


def fill_exiobase(inventories, native_flows, cache, output, coefficients=None):
    """Insert local coefficients into the marked tabs and preserve all other workbook parts."""
    import pandas as pd
    from database_disaggregation.core.geography import Geography
    from database_disaggregation.core.matching_utils import load_matching_rows
    from database_disaggregation.core.parent_budgets import _sector_index
    from database_disaggregation.reconciliation.audit import Audit
    from database_disaggregation.reconciliation.baseline import NativeBaseline
    from database_disaggregation.reconciliation.profiles import ProfileBuilder, balance_profile

    recipe = json.loads((inventories/'exiobase-profiles.json').read_text())
    policy = json.loads((inventories/'policy.json').read_text())
    geo = Geography.read(inventories/'geography.json')
    matching = load_matching_rows(HERE.parents[1]/'data/GTAP12_matching.xlsx')
    native = NativeBaseline(native_flows)
    geo.validate(native.regions)
    if len(geo.regions) != 75 or len(native.sectors) != 76:
        raise ValueError('Expected the 163-region GTAP-Power v12a benchmark and D2.8 geography.')
    x = pd.read_parquet(native_flows/'X.parquet').iloc[:, 0]
    x.index = _sector_index(x.index)
    x = x.reindex(native.budgets.output.index)
    if x.isna().any():
        raise ValueError('Native GTAP output does not match the benchmark accounts.')
    native.budgets = replace(native.budgets, output=x)
    native.profile = lru_cache(maxsize=2048)(native.profile)

    if coefficients is None:
        coefficients = prepare_exiobase(cache, inventories/'exiobase-concordance.json',
                                        cache/'coefficients.csv')
    with (TemporaryDirectory(prefix='d28-exio-') as temp,
          ZipFile(inventories/'add_sectors.xlsx') as workbook):
        directory = Path(temp)
        split_coefficients(coefficients, {item['activity'] for item in recipe.values()}, directory)
        sheets = parts(workbook)
        _, master = master_rows(workbook, sheets)
        parents = {sector: parent for _, _, sector, _, parent in master}
        destinations = defaultdict(list)
        for _, region, sector, tab, _ in master:
            if tab in recipe:
                destinations[sector].append((region, tab))
        if set(recipe) != {tab for rows in destinations.values() for _, tab in rows}:
            raise ValueError('EXIOBASE recipe does not match the workbook profile tabs.')
        audit = Audit(directory/'audit')
        builder = ProfileBuilder(native, geo, parents, {}, policy, audit)
        updates = {}
        try:
            for sector, rows in destinations.items():
                activity = recipe[rows[0][1]]['activity']
                profiles, items, factors = source_profiles(activity, sector, directory/f'{activity}.csv', matching)
                parent = parents[sector]
                canonical = {}
                for region, tab in rows:
                    combined = defaultdict(float)
                    for donor, weight in recipe[tab]['donors'].items():
                        if donor == 'GTAP_PARENT':
                            members = tuple(r for r in native.regions if geo.mapping[r] == region)
                            values, _ = native.profile(members, parent)
                        else:
                            if donor not in canonical:
                                if donor not in profiles:
                                    raise ValueError(f'EXIOBASE has no {activity} profile for {donor}')
                                native_rows = [
                                    {'Quantity': q, 'Unit': policy['currency_unit'], 'Input': item,
                                     'Item type': kind, 'DB Item': item,
                                     'DB Region': 'GLOBAL' if kind == 'Sector' else None,
                                     'Change type': 'Update'}
                                    for (kind, item, _), q in profiles[donor].items()
                                ]
                                canonical[donor] = builder.canonical(native_rows, donor, parent, items, factors, {})
                            values = canonical[donor]
                        for row in values:
                            combined[tuple(row[field] for field in FIELDS[1:])] += weight * row['Quantity']
                    adjusted = balance_profile(
                        [dict(zip(FIELDS, (value, *key), strict=True)) for key, value in combined.items() if value],
                        policy, audit, sector=sector, region=region,
                    )
                    name = sheets[tab]
                    updates[name] = replace_inventory(workbook.read(name),
                                                      ([row[key] for key in FIELDS] for row in adjusted))
        finally:
            audit.close()
        write_copy(workbook, output, updates)
    return len(updates)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inventories', type=Path, required=True)
    parser.add_argument('--native-flows', type=Path, required=True)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--coefficients', type=Path, help='Reuse an already calculated local coefficient CSV')
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f'Use a new workbook path: {args.output}')
    print(fill_exiobase(args.inventories, args.native_flows, args.cache, args.output, args.coefficients),
          'EXIOBASE profiles filled')
