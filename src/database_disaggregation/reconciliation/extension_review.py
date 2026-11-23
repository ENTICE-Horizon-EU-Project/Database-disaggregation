"""Read-only source and residual-budget review before extending a saved result.

No targets are chosen, missing countries are not filled, and no optimization
or production-input preparation is called. Conflicting observations remain
separate; their lower/upper envelopes are diagnostic, not adopted estimates.
"""
from collections import defaultdict
from io import BytesIO
import hashlib
import json
import math
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils.cell import column_index_from_string, get_column_letter

from database_disaggregation.core.geography import Geography
from database_disaggregation.core.registry import Registry
from database_disaggregation.reconciliation.audit import file_sha256


def read_candidate(path, rule):
    raw = Path(path).read_bytes()
    book = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    formulas = load_workbook(BytesIO(raw), read_only=True, data_only=False)
    try:
        column = column_index_from_string(rule['production_column'])
        ws = book['Total production']
        if ws.cell(1, column).value != '2023 Value' or ws.cell(2, column).value != rule['production_unit']:
            raise ValueError(f'Production year/unit header changed: {path}')
        observations = []
        values = ws.iter_rows(min_row=3, max_col=column, values_only=True)
        expressions = formulas['Total production'].iter_rows(min_row=3, max_col=column, values_only=True)
        uncached = []
        for number, (row, expression) in enumerate(zip(values, expressions), 3):
            if row[0] is None:
                continue
            value = row[column - 1]
            formula = expression[column - 1]
            formula = formula if isinstance(formula, str) and formula.startswith('=') else None
            cell = f'{rule["production_column"]}{number}'
            if value is None:
                if formula:
                    uncached.append(cell)
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError(f'Invalid production observation: {path}:{cell}')
            observations.append(dict(identifier=str(row[0]).strip(), value=float(value),
                                     cell=cell, formula=formula))
        recipe = list(book['Unit process'].iter_rows(max_row=max(rule['recipe_rows']), values_only=True))
        profiles = []
        for col in range(6, len(recipe[0])):
            shares = [recipe[row - 1][col] for row in rule['recipe_rows']]
            if all(value is None for value in shares):
                continue
            if any(isinstance(value, bool) or not isinstance(value, (int, float))
                   or not math.isfinite(value) or value < 0 for value in shares):
                raise ValueError(f'Incomplete or invalid recipe column: {path}:{get_column_letter(col + 1)}')
            profiles.append(dict(identifier=recipe[0][col], row_sum=math.fsum(shares),
                components=[dict(label=recipe[row - 1][1], value=float(value),
                                 cell=f'{get_column_letter(col + 1)}{row}')
                            for row, value in zip(rule['recipe_rows'], shares)]))
        declared = book['General info']['D5'].value
        return dict(source=str(Path(path).resolve()), sha256=hashlib.sha256(raw).hexdigest(),
                    production_unit=rule['production_unit'], observations=observations,
                    uncached_production_cells=uncached, profiles=profiles,
                    declared_activity=declared, expected_activity=rule['name'],
                    activity_label_conflict=declared != rule['name'],
                    pending_decisions=rule['pending_decisions'])
    finally:
        book.close()
        formulas.close()


def observation_envelopes(observations, resolve, mapping, aliases=None):
    """Count repeated estimates once and retain disagreement as bounds."""
    by_country, unresolved = defaultdict(list), []
    for observation in observations:
        identifier = observation['identifier']
        try:
            members = resolve((aliases or {}).get(identifier, identifier))
        except LookupError:
            unresolved.append(dict(observation, reason='Country/region mapping is unresolved; not allocated.'))
            continue
        if len(members) != 1 or members[0] not in mapping:
            raise ValueError(f'Expected one mapped source region: {identifier}')
        by_country[members[0]].append(observation)
    countries, conflicts = [], []
    for native, rows in sorted(by_country.items()):
        distinct = sorted({row['value'] for row in rows})
        record = dict(native_region=native, model_region=mapping[native],
                      lower=min(distinct), upper=max(distinct), source_rows=rows)
        countries.append(record)
        if len(distinct) > 1:
            conflicts.append(record)
    grouped = defaultdict(lambda: dict(lower=0., upper=0., observed_native_regions=[]))
    for row in countries:
        group = grouped[row['model_region']]
        group['lower'] += row['lower']
        group['upper'] += row['upper']
        group['observed_native_regions'].append(row['native_region'])
    return dict(countries=countries, conflicts=conflicts, unresolved_observations=unresolved,
                by_model_region=dict(grouped))


def compare_residual_budgets(capacities, envelopes, hys_usd_per_kg):
    if isinstance(hys_usd_per_kg, bool) or not math.isfinite(hys_usd_per_kg) or hys_usd_per_kg <= 0:
        raise ValueError('A positive explicit HYS valuation scenario is required.')
    rows = []
    for region, capacity in sorted(capacities.items()):
        if not math.isfinite(capacity) or capacity < 0:
            raise ValueError(f'Invalid residual parent output: {region}')
        observed = {s: envelopes[s]['by_model_region'].get(region) for s in ('AMM', 'HYS')}
        lower = upper = 0.
        contributions = {}
        for sector, record in observed.items():
            if record is None:
                contributions[sector] = None
                continue
            # Source AMM is M USD; source HYS is tonnes/year. 1 tonne is
            # 1000 kg; dividing USD by 1e6 gives M USD. This is a scenario.
            factor = 1. if sector == 'AMM' else hys_usd_per_kg / 1000.
            contributions[sector] = dict(lower_MUSD=record['lower'] * factor,
                                        upper_MUSD=record['upper'] * factor,
                                        observed_native_regions=record['observed_native_regions'])
            lower += contributions[sector]['lower_MUSD']
            upper += contributions[sector]['upper_MUSD']
        rows.append(dict(region=region, residual_CHM_MUSD=float(capacity),
            observed_contributions=contributions,
            known_lower_MUSD=lower if any(observed.values()) else None,
            known_upper_MUSD=upper if any(observed.values()) else None,
            lower_excess_MUSD=max(0., lower - capacity) if any(observed.values()) else None,
            upper_excess_MUSD=max(0., upper - capacity) if any(observed.values()) else None,
            full_output_coverage_certified=False))
    return dict(hys_valuation_scenario_USD_per_kg=hys_usd_per_kg, rows=rows,
                interpretation='Known observations only; no missing-output estimation, target fitting or feasibility certification.')


def review_extension(checkpoint, data_root, geography, config, hys_scenarios, output):
    import pandas as pd
    checkpoint, data_root, output = map(Path, (checkpoint, data_root, output))
    if output.exists() or output.resolve().is_relative_to(checkpoint.resolve()):
        raise ValueError('Use a new review directory outside the immutable checkpoint.')
    rules = json.loads(Path(config).read_text())
    if rules.get('format') != 'entice-sector-extension-review-v1':
        raise ValueError('Unsupported extension review configuration.')
    state_raw = (checkpoint/'state.json').read_bytes()
    state = json.loads(state_raw)
    if state.get('format') != 'mario-sector-steps-v1' or state.get('status') != 'complete':
        raise ValueError('Use the accepted pre-finalization sector-step checkpoint.')
    if set(rules['sectors']) & set(state.get('completed_sectors', [])):
        raise ValueError('Candidate activity already exists in the checkpoint.')
    x_file = checkpoint/'flows/X.parquet'
    x_digest = file_sha256(x_file)
    if state['files'].get('flows/X.parquet') != x_digest:
        raise ValueError('Checkpoint X hash changed or is absent from the manifest.')
    geo = Geography.read(geography)
    x = pd.read_parquet(x_file).iloc[:, 0]
    parent = x.loc[x.index.get_level_values(-1) == rules['parent']]
    capacities = {label[0]: float(value) for label, value in parent.items()}
    if set(capacities) != set(geo.regions):
        raise ValueError('Region mapping and remaining parent-output axes differ.')
    registry = Registry.load()
    sources, envelopes = {}, {}
    for code, rule in rules['sectors'].items():
        sources[code] = read_candidate(data_root/rule['file'], rule)
        envelopes[code] = observation_envelopes(sources[code]['observations'], registry.members,
                                               geo.mapping, rules.get('country_aliases'))
    scenarios = [compare_residual_budgets(capacities, envelopes, p) for p in hys_scenarios]
    if file_sha256(x_file) != x_digest:
        raise ValueError('Checkpoint X changed during the review.')
    for source in sources.values():
        if file_sha256(source['source']) != source['sha256']:
            raise ValueError(f'Source changed during the review: {source["source"]}')
    report = dict(format=rules['format'], status='review_required', checkpoint=str(checkpoint.resolve()),
        integration_scope=rules.get('integration_scope', []), deferred_by_user=rules.get('deferred_by_user', []),
        checkpoint_state_sha256=hashlib.sha256(state_raw).hexdigest(),
        checkpoint_X_sha256=x_digest, verified_checkpoint_files=['flows/X.parquet'],
        full_checkpoint_integrity_checked=False,
        completed_source_accounts=len(state.get('completed_sectors', [])),
        retained_identity_aliases={'NCM': 'NMC'}, regions=len(capacities),
        sources=sources, observation_envelopes=envelopes, budget_scenarios=scenarios,
        config_sha256=file_sha256(config), geography_sha256=file_sha256(geography),
        valuation_adopted=False, target_reconciliation_run=False, optimization_run=False,
        production_inputs_prepared=False, source_database_modified=False,
        comparison_scope='Independent output capacity only; domestic, trade and full MRIO feasibility remain to be checked.',
        next_step='Resolve source conflicts and recipe/valuation decisions before preparing the two-sector workbook.')
    output.mkdir(parents=True, exist_ok=False)
    (output/'review.json').write_text(json.dumps(report, indent=2, allow_nan=False)+'\n')
    return report
