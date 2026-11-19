"""Allocate observed direct extensions within each original GTAP parent budget."""
from dataclasses import dataclass
import math
from pathlib import Path

import numpy as np
import pandas as pd

from database_disaggregation.export.flows import FlowSource


@dataclass
class EnvironmentalResult:
    emissions: pd.DataFrame
    observations: pd.DataFrame
    allocation: pd.DataFrame
    report: dict
    final_demand: pd.DataFrame | None = None


def recalculate_extensions(database, baseline, observations, *, parents=None, geography=None,
                           original_gtap=None, conflicts='raise', atol=1e-10, rtol=1e-8):
    """Rebuild E from the pre-split budget and explicit, canonical observations.

    Observations contain Region, Sector, Account, Quantity, Unit, Kind and Source.
    Kind is total or coefficient (physical units per database monetary-output unit).
    All values describe direct releases or energy consumption in the selected
    model geography. Components must be combined and units converted upstream.
    Missing child observations retain their mass in the residual parent.
    original_gtap reconstructs E and EY from the delivered CSV directory/ZIP,
    including output/process records with SRC=TOT, before allocating children.

    conflicts='retain_parent' leaves a conflicting region/account/family budget
    in the parent and records all rejected observations for that coordinate.
    """
    if conflicts not in ('raise', 'retain_parent'):
        raise ValueError('conflicts must be raise or retain_parent.')
    if not np.isfinite([atol, rtol]).all() or min(atol, rtol) < 0:
        raise ValueError('Tolerances must be finite and nonnegative.')
    result = database if isinstance(database, FlowSource) else FlowSource(database)
    native = baseline if isinstance(baseline, FlowSource) else FlowSource(baseline)
    output = result.read('X')
    inactive_children = []
    if parents is None:
        declared = result.metadata.get('sector_parents', {})
        active = set(output.index.get_level_values(-1))
        inactive_children = sorted(set(declared)-active)
        parents = {child:parent for child,parent in declared.items() if child in active}
    else:
        parents = dict(parents)
    if not parents:
        raise ValueError('Supply the complete child-to-original-parent mapping.')
    if set(parents) & set(parents.values()):
        raise ValueError('Parent mapping must resolve every child to an original baseline sector.')
    from database_disaggregation.original_extensions import CO2_DEFINITION, read_original_extensions
    final_demand, recovery = None, None
    if original_gtap is not None:
        original, final_demand, recovery = read_original_extensions(native, original_gtap)
    else:
        original = native.read('E')
    if geography is not None:
        from database_disaggregation.core.geography import aggregate_frame
        original = aggregate_frame(original, geography)
        if final_demand is not None:
            final_demand = aggregate_frame(final_demand, geography)
    current = result.read('E')
    if not current.columns.equals(output.index) or output.shape[1] != 1:
        raise ValueError('E columns must match the saved X axis.')
    if not original.index.equals(current.index):
        original = original.reindex(current.index)
    if final_demand is not None:
        target = result.read('EY')
        final_demand = final_demand.reindex(index=target.index, columns=target.columns)
        if not np.isfinite(final_demand.to_numpy()).all():
            raise ValueError('Original GTAP EY must cover the result final-demand axes.')
    if original.isna().any().any() or not np.isfinite(original.to_numpy()).all():
        raise ValueError('Baseline extension accounts must cover the result accounts with finite values.')
    if not np.isfinite(output.to_numpy()).all() or (output.to_numpy() < 0).any():
        raise ValueError('Output must be finite and nonnegative.')
    for account in current.index:
        if native.units['Satellite account'].loc[account, 'unit'] != result.units['Satellite account'].loc[account, 'unit']:
            raise ValueError(f'Baseline/result unit mismatch for {account}.')
    regions = output.index.get_level_values('Region').unique()
    sectors = output.index.get_level_values(-1).unique()
    original_sectors = set(original.columns.get_level_values(-1))
    if set(sectors) != original_sectors | set(parents) or set(parents.values()) - original_sectors:
        raise ValueError('Baseline sectors and the complete child mapping must cover the result sectors.')
    if set(original.columns.get_level_values('Region')) != set(regions):
        raise ValueError('Baseline and result must use the same producing regions.')
    required = ['Region', 'Sector', 'Account', 'Quantity', 'Unit', 'Kind', 'Source']
    observed = pd.read_csv(observations, keep_default_na=False) if isinstance(observations, (str, Path)) else pd.DataFrame(observations).copy()
    if not set(required).issubset(observed.columns):
        raise ValueError(f'Observations require columns {required}.')
    observed = observed.reset_index(drop=True)
    for column in ('ReportedComponents', 'EmissionCoverage'):
        if column not in observed:
            observed[column] = 'Unspecified in the supplied observation.'
        else:
            observed[column] = observed[column].fillna('Unspecified in the supplied observation.')
    if observed.duplicated(['Region', 'Sector', 'Account']).any():
        raise ValueError('Duplicate environmental coordinate; combine documented nonoverlapping components first.')
    observed['Allocated'] = 0.
    observed['Status'] = 'pending'
    values = {}
    for i, row in observed.iterrows():
        region, child, account = row['Region'], row['Sector'], row['Account']
        if region not in regions or child not in parents or account not in current.index:
            raise ValueError(f'Out-of-domain environmental observation: {region}/{child}/{account}')
        quantity = float(row['Quantity'])
        if not math.isfinite(quantity) or quantity < 0 or not str(row['Source']).strip():
            raise ValueError('Observations require finite nonnegative values and source attribution.')
        if row['Unit'] != result.units['Satellite account'].loc[account, 'unit']:
            raise ValueError(f'Incompatible observation unit for {account}: {row["Unit"]}')
        if row['Kind'] == 'coefficient':
            quantity *= float(output.loc[(region, 'Sector', child)].iloc[0])
        elif row['Kind'] != 'total':
            raise ValueError('Observation Kind must be total or coefficient.')
        if not math.isfinite(quantity):
            raise ValueError('Nonfinite environmental total after applying output.')
        if quantity > 0 and float(output.loc[(region, 'Sector', child)].iloc[0]) == 0:
            raise ValueError(f'Positive direct releases require positive child output: {region}/{child}')
        values[(region, child, account)] = (i, quantity)
    rebuilt = pd.DataFrame(0., index=current.index, columns=current.columns)
    allocations, conflicts_found = [], []
    families = {parent: [child for child, p in parents.items() if p == parent]
                for parent in set(parents.values())}
    for region in regions:
        for parent in sorted(original_sectors):
            parent_key = (region, 'Sector', parent)
            if parent_key not in original.columns:
                raise ValueError(f'Missing baseline coordinate {parent_key}')
            for account in original.index:
                budget = float(original.loc[account, parent_key])
                children = families.get(parent, [])
                selected = [values[(region, c, account)] for c in children if (region, c, account) in values]
                total = math.fsum(q for _, q in selected)
                tolerance = atol + rtol * abs(budget)
                conflict = budget < 0 or total > budget + tolerance
                if conflict and selected:
                    detail = dict(Region=region, Parent=parent, Account=account, Budget=budget, Observed=total)
                    conflicts_found.append(detail)
                    if conflicts == 'raise':
                        raise ValueError(f'Environmental observations exceed the parent budget: {detail}')
                    for i, _ in selected:
                        observed.loc[i, 'Status'] = 'conflict_retained_in_parent'
                    total = 0.
                else:
                    # A sub-tolerance excess is recorded as a numerical adjustment.
                    factor = min(1., max(0., budget) / total) if total else 1.
                    for child in children:
                        key = region, child, account
                        if key in values:
                            i, quantity = values[key]
                            allocated = quantity * factor
                            rebuilt.loc[account, (region, 'Sector', child)] = allocated
                            observed.loc[i, ['Allocated', 'Status']] = [allocated, 'accepted' if factor == 1. else 'roundoff_adjusted']
                    total = math.fsum(float(rebuilt.loc[account, (region, 'Sector', c)]) for c in children)
                rebuilt.loc[account, parent_key] = budget - total
                if children:
                    allocations.append(dict(Region=region, Parent=parent, Account=account,
                        Budget=budget, Children=total, Residual=budget-total,
                        Observed_children=len(selected), Unobserved_children=len(children)-len(selected),
                        Status='conflict' if conflict and selected else 'allocated' if selected else 'unobserved'))
    # Verify the full family totals, including untouched parents and explicit zeros.
    collapsed = rebuilt.copy()
    arrays = [collapsed.columns.get_level_values(i) for i in range(collapsed.columns.nlevels)]
    arrays[-1] = [parents.get(v, v) for v in arrays[-1]]
    collapsed.columns = pd.MultiIndex.from_arrays(arrays, names=collapsed.columns.names)
    collapsed = collapsed.T.groupby(level=list(range(collapsed.columns.nlevels))).sum().T
    reference = original.reindex(columns=collapsed.columns)
    if not np.allclose(collapsed, reference, atol=atol, rtol=rtol):
        raise ArithmeticError('Rebuilt extensions failed parent reaggregation.')
    allocation = pd.DataFrame(allocations)
    report = dict(format='entice-environmental-allocation-v1', conflicts=conflicts_found,
        conflict_policy=conflicts, observations=len(observed),
        accepted_observations=int(observed['Status'].isin(['accepted', 'roundoff_adjusted']).sum()),
        unobserved_family_cells=int((allocation['Status'] == 'unobserved').sum()),
        parent_reaggregation_passed=True,
        maximum_reaggregation_error=float(np.abs(collapsed.to_numpy()-reference.to_numpy()).max(initial=0.)),
        status='partial' if conflicts_found or (allocation['Unobserved_children'] > 0).any() else 'complete',
        missing_observations='Retained in residual parent; child zero denotes unallocated coverage.',
        baseline=native.provenance(), co2=CO2_DEFINITION,
        inactive_declared_children=inactive_children,
        original_gtap_reconstruction=recovery,
        final_demand_extensions='Reconstructed from original GTAP records.' if final_demand is not None else 'As supplied.')
    return EnvironmentalResult(rebuilt, observed, allocation, report, final_demand)
