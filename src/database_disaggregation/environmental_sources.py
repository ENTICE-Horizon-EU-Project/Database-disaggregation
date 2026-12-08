"""Traceable adapters for collected direct releases and historical intensities."""
from collections import defaultdict
import json
import math
from pathlib import Path
import re

from openpyxl import load_workbook
import pandas as pd

from database_disaggregation.core.paths import PROJECT_ROOT
from database_disaggregation.core.registry import Registry, normalise
from database_disaggregation.export.flows import FlowSource, digest


OBSERVATION_COLUMNS = ['Region','Sector','Account','Quantity','Unit','Kind','Source','Assumption',
                       'ReportedComponents','EmissionCoverage']


def collect_template_observations(database, data_root):
    """Read GLOBAL direct mass and energy coefficients from partner templates.

    Regional profiles, CO2-equivalent aggregates, physical functional units and
    unknown units are reported for review. No donor profile is fabricated.
    Nonoverlapping process/combustion components are summed by physical gas.
    """
    source = database if isinstance(database, FlowSource) else FlowSource(database)
    output = source.read('X')
    active = set(output.index.get_level_values(-1))
    regions = output.index.get_level_values('Region').unique()
    policy = json.loads((PROJECT_ROOT/'config/cleaning-policy.json').read_text())
    registry = Registry.load()
    rows, excluded, files = [], [], {}
    for sector in sorted(active & registry.sectors.keys()):
        rule = policy['sectors'].get(sector, {}).get('output_source', {})
        filename = rule.get('file', 'Inventory_'+registry.sectors[sector]['name']+'.xlsx')
        path = Path(data_root)/'Data collection/Final'/filename
        if not path.is_file():
            continue
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            if 'Unit process' not in book:
                continue
            table = iter(book['Unit process'].values)
            names, types, functional, _, _ = [next(table) for _ in range(5)]
            totals, evidence, components = defaultdict(float), defaultdict(list), defaultdict(set)
            for number, row in enumerate(table, 6):
                if row[0] not in ('Emissions', 'Energy'):
                    continue
                for col in range(6, min(len(row)-1, len(names)), 2):
                    value = row[col]
                    if value is None or not isinstance(value, (int, float)) or isinstance(value, bool):
                        continue
                    identifier = f'{path}:Unit process row {number}, column {col+1}'
                    label = str(row[2] or row[1]).strip()
                    unit = str(row[col+1] or '').strip()
                    reason = None
                    gas = re.match(r'^(CO2|CH4|N2O|SF6|BC|CO|NH3|NMVOC|NOX|OC|PM10|PM2\.5|SO2)(?:\s|$)', label, flags=re.IGNORECASE)
                    account = gas.group(1).upper() if gas else None
                    account = 'PM2' if account == 'PM2.5' and 'PM2' in source.units['Satellite account'].index else account
                    conversion = 0.001 if unit == 'kg' else 1.
                    target_unit = 'M ton'
                    if row[0] == 'Energy':
                        account, target_unit = 'energy', 'M toe'
                        conversions = {'GJ':1/41.868, 'MJ':1/41868, 'kWh':.0036/41.868,
                                       'MWh':3.6/41.868, 'GWh':3600/41.868, 'toe':1.}
                        conversion = conversions.get(unit)
                        notes = normalise(row[5] or '')
                        if conversion is None:
                            reason = 'Unknown physical energy unit.'
                        elif any(term in notes for term in ('internal', 'by-product', 'autoproduction', 'self-sufficiency')):
                            reason = 'Internal/recovered/autoproduced energy kept for scope review; external-input components allocated separately.'
                    elif account is None:
                        reason = 'Unmapped emission label or aggregate GHG indicator.'
                    elif unit not in ('t', 'kg', 'tonne', 'tonnes'):
                        reason = 'Physical gas mass required; CO2-equivalent values need their source GWP convention.'
                    if reason is None and str(names[col]).strip().upper() != 'GLOBAL':
                        reason = 'Regional profile requires explicit country coverage and output weights.'
                    if reason is None and (types[col] != 'monetary' or functional[col+1] != 'USD' or not isinstance(functional[col], (int,float)) or functional[col] <= 0):
                        reason = 'Expected a monetary functional unit in USD.'
                    if reason is None and account not in source.units['Satellite account'].index:
                        reason = 'Emission account absent from the baseline.'
                    if reason is None and source.units['Satellite account'].loc[account, 'unit'] != target_unit:
                        reason = f'Template adapter expects baseline physical units {target_unit}.'
                    if reason:
                        excluded.append(dict(Sector=sector, Source=identifier, Label=label, Quantity=value, Unit=unit, Reason=reason))
                        continue
                    if not math.isfinite(value) or value < 0:
                        raise ValueError(f'Invalid direct release in {identifier}')
                    component = normalise(label)
                    component_kind = (normalise(row[1]) if row[0] == 'Energy' else
                                      'process' if 'process' in component else
                                      'combustion' if 'combustion' in component else 'total')
                    seen = components[account]
                    if component_kind in seen or (seen and ('total' in seen or component_kind == 'total')):
                        raise ValueError(f'Overlapping direct emission components for {sector}/{account}.')
                    seen.add(component_kind)
                    # t/USD and Mton/MUSD have the same numerical coefficient.
                    totals[account] += value / functional[col] * conversion
                    evidence[account].append(identifier)
            for account, coefficient in totals.items():
                for region in regions:
                    rows.append(dict(Region=region, Sector=sector, Account=account, Quantity=coefficient,
                        Unit='M toe' if account == 'energy' else 'M ton', Kind='coefficient', Source=' | '.join(evidence[account]),
                        Assumption='GLOBAL template intensity per USD transferred to solved 2023 output; disjoint direct release/external-energy components added; 1 toe = 41.868 GJ.',
                        ReportedComponents='Unspecified' if 'total' in components[account] else '; '.join(sorted(components[account])),
                        EmissionCoverage='Available reported components; the combustion/production/process split is delegated to Maksym.'))
            if totals or any(e['Sector'] == sector for e in excluded):
                files[str(path)] = digest(path)
        finally:
            book.close()
    return pd.DataFrame(rows, columns=OBSERVATION_COLUMNS), {'files':files, 'excluded':excluded}


def collect_historical_observations(database, data_root, geography, *, usd_2017_to_2023):
    """Transfer 2017 direct intensities at constant real monetary intensity.

    This explicit proxy applies EMQO cement output-based releases and barley
    crop-residue N2O to solved 2023 output. It uses observed-country aggregates
    within each model region and records every source and the price conversion.
    """
    if not math.isfinite(usd_2017_to_2023) or usd_2017_to_2023 <= 0:
        raise ValueError('Supply a finite positive 2017-to-2023 USD price factor.')
    source = database if isinstance(database, FlowSource) else FlowSource(database)
    active = set(source.read('X').index.get_level_values(-1))
    root = Path(data_root)
    rows, files, excluded = [], {}, []
    assumption = ('2017 direct releases per real monetary output transferred to solved 2023 output; '
                  f'2017 USD converted to 2023 USD with factor {usd_2017_to_2023}; '
                  'observed-country pooled intensity applied within each model region.')
    if 'CEM' in active:
        folder = root/'Data collection/Raw data/ICCS/Purdue data on traditional cement'
        emission_path, output_path = folder/'EMQO.CSV', folder/'OUTV.CSV'
        emissions = pd.read_csv(emission_path, skiprows=1, keep_default_na=False)
        output = pd.read_csv(output_path, skiprows=1, keep_default_na=False)
        emissions = emissions.loc[emissions.ACTS.str.casefold() == 'cem'].copy()
        emissions['EM'] = emissions.EM.replace({'PM2_5':'PM2', 'CC4F8':'cC4F8'})
        output = output.loc[output.NEWSEC.str.casefold() == 'cem'].copy()
        emissions['REG'] = emissions.REG.str.upper()
        output['REG'] = output.REG.str.upper()
        if emissions.duplicated(['EM','REG']).any() or output.duplicated('REG').any():
            raise ValueError('Duplicate historical cement coordinates.')
        denominator = output.set_index('REG')['Value'].to_dict()
        totals = defaultdict(float)
        budgets = defaultdict(dict)
        for row in emissions.itertuples(index=False):
            account, country, quantity = row.EM, row.REG, float(row.Value)
            if account not in source.units['Satellite account'].index or country not in geography.mapping:
                excluded.append(dict(Sector='CEM', Account=account, Region=country, Reason='Unmapped historical coordinate.'))
                continue
            value = float(denominator.get(country, 0.))
            if not math.isfinite(quantity) or quantity < 0 or not math.isfinite(value) or value <= 0:
                if quantity != 0:
                    excluded.append(dict(Sector='CEM', Account=account, Region=country, Reason='Positive release without valid 2017 output.'))
                continue
            group = geography.mapping[country]
            totals[(group, account)] += quantity
            budgets[(group, account)][country] = value
        for (region, account), quantity in sorted(totals.items()):
            rows.append(dict(Region=region, Sector='CEM', Account=account,
                Quantity=quantity/(math.fsum(budgets[(region,account)].values())*usd_2017_to_2023),
                Unit='M ton', Kind='coefficient', Source=f'{emission_path} | {output_path}', Assumption=assumption,
                ReportedComponents='Output-based releases (EMQO)',
                EmissionCoverage='Reported output-based component; combustion coverage is unverified.'))
        files.update({str(p):digest(p) for p in (emission_path,output_path)})
    if 'BAR' in active:
        emission_path = root/'Data collection/Raw data/CMCC/eNextGen sources/Emissions_Cultivation of barley_2502205_CMCC_AWY.xlsx'
        output_path = root/'Data collection/Final/Inventory_Cultivation of barley.xlsx'
        book = load_workbook(output_path, read_only=True, data_only=True)
        try:
            lookup = {normalise(v):r['id'] for r in Registry.load().regions() for v in (r['id'],r['name'])}
            for row in book['Region'].iter_rows(min_row=3,values_only=True):
                if len(row)>2 and row[1] and row[2] in geography.mapping:
                    lookup[normalise(row[1])] = row[2]
            outputs = {}
            for row in book['Total production'].iter_rows(min_row=3,values_only=True):
                country = lookup.get(normalise(row[0]))
                if country and isinstance(row[4], (int,float)) and row[4] > 0:
                    if country in outputs and outputs[country] != row[4]:
                        raise ValueError(f'Duplicate barley output for {country}.')
                    outputs[country] = float(row[4])
        finally:
            book.close()
        book = load_workbook(emission_path, read_only=True, data_only=True)
        try:
            totals, denominators = defaultdict(float), defaultdict(dict)
            for row in book['N2O_residue_barley'].iter_rows(min_row=2,values_only=True):
                country, year = row[2], row[5]
                if year != 2017 or country not in geography.mapping or country not in outputs:
                    excluded.append(dict(Sector='BAR', Region=country, Reason='Missing matching 2017 monetary output or geography.'))
                    continue
                # Production tonnes times kg N2O/tonne gives kg N2O.
                quantity = float(row[8])*float(row[10])/1e9
                if not math.isfinite(quantity) or quantity < 0:
                    raise ValueError('Invalid crop-residue N2O observation.')
                group = geography.mapping[country]
                totals[group] += quantity
                denominators[group][country] = outputs[country]
            for region, quantity in sorted(totals.items()):
                rows.append(dict(Region=region, Sector='BAR', Account='N2O',
                    Quantity=quantity/(math.fsum(denominators[region].values())*usd_2017_to_2023),
                    Unit='M ton', Kind='coefficient', Source=f'{emission_path}:N2O_residue_barley | {output_path}:Total production 2017',
                    Assumption=assumption+' Crop-residue component only; cereal CO2-equivalent aggregate excluded.',
                    ReportedComponents='Crop-residue N2O', EmissionCoverage='Crop-residue component only.'))
        finally:
            book.close()
        files.update({str(p):digest(p) for p in (emission_path,output_path)})
    return pd.DataFrame(rows, columns=OBSERVATION_COLUMNS), {'files':files, 'excluded':excluded,
        'historical_intensity_assumption':assumption}
