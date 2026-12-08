"""Reuse verified complete GTAP physical budgets without reading the CSV ZIP."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from database_disaggregation.export.flows import FlowSource, digest


def read_exported_extension_budget(baseline, package):
    """Undo a verified child allocation to recover original E and EY.

    The earlier package must include the original-source mass audit, explicit
    child/parent catalogue and allocation budgets. Its GDX is read only for
    EAGG and the associated domains. Every parent cell and global account total
    is checked before the recovered budgets can be reused.
    """
    import gams.transfer as gt

    baseline = baseline if isinstance(baseline, FlowSource) else FlowSource(baseline)
    package = Path(package).resolve()
    manifest_path = package/'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    if manifest.get('format') != 'entice-gtap-aggregate-v1':
        raise ValueError('Expected a verified GTAP aggregate export.')
    candidates = [n for n in manifest['files'] if Path(n).suffix.lower() == '.gdx']
    if len(candidates) != 1:
        raise ValueError('Expected exactly one reference GDX.')
    names = [candidates[0], 'environmental_report.json', 'environmental_allocation.csv',
             'sector_catalogue.csv', 'verification.json']
    hashes = {}
    for name in names:
        path = (package/name).resolve()
        if not path.is_relative_to(package):
            raise ValueError('Reference path escapes its package.')
        hashes[name] = digest(path)
        if hashes[name] != manifest['files'].get(name):
            raise ValueError(f'Reference checksum failed: {name}')
    report = json.loads((package/'environmental_report.json').read_text())
    recovery = report.get('original_gtap_reconstruction') or {}
    verified = json.loads((package/'verification.json').read_text())
    if not (recovery.get('source_mass_preserved') and verified.get('exact_round_trip')
            and verified.get('original_extension_mass_preserved')
            and report.get('parent_reaggregation_passed')):
        raise ValueError('Reference lacks verified complete original extension budgets.')
    catalogue = pd.read_csv(package/'sector_catalogue.csv', keep_default_na=False)
    added = catalogue.loc[(catalogue.Status == 'added') & catalogue.InGDX.astype(str).str.lower().eq('true')]
    if added.Code.duplicated().any() or (added.Parent == '').any():
        raise ValueError('Ambiguous reference child/parent catalogue.')
    parents = dict(zip(added.Code, added.Parent))
    original_e, original_ey = baseline.read('E'), baseline.read('EY')
    e = pd.DataFrame(0., index=original_e.index, columns=original_e.columns)
    ey = pd.DataFrame(0., index=original_ey.index, columns=original_ey.columns)
    if not e.index.equals(ey.index):
        raise ValueError('Baseline physical accounts differ between E and EY.')
    base_sectors = set(e.columns.get_level_values(-1))
    if set(parents) & base_sectors or set(parents.values()) - base_sectors:
        raise ValueError('Reference parents do not resolve to original baseline sectors.')
    loaded = gt.Container()
    loaded.read(package/candidates[0], symbols=['comm','reg','fd','ext','agt','unit','ext_unit','EAGG'])
    if set(loaded['comm'].toList()) != base_sectors | set(parents):
        raise ValueError('Reference catalogue does not cover every GDX sector.')
    for account, unit in loaded['ext_unit'].toList():
        if baseline.units['Satellite account'].loc[account, 'unit'] != unit:
            raise ValueError(f'Reference unit mismatch for {account}.')
    if set(loaded['ext'].toList()) != set(e.index):
        raise ValueError('Reference physical account scope differs from baseline.')
    records = loaded['EAGG'].records.set_axis(['Account','Agent','Region','Value'],axis=1)
    if not np.isfinite(records.Value.to_numpy()).all() or records.duplicated(['Account','Agent','Region']).any():
        raise ValueError('Reference EAGG contains invalid or duplicate coordinates.')
    production = records.Agent.isin(base_sectors | set(parents))
    for mask, frame in [(production,e), (~production,ey)]:
        part = records.loc[mask]
        users = [parents.get(s,s) for s in part.Agent] if frame is e else list(part.Agent)
        columns = pd.MultiIndex.from_arrays([part.Region,[frame.columns.get_level_values(1)[0]]*len(part),users])
        rows, cols = frame.index.get_indexer(part.Account), frame.columns.get_indexer(columns)
        if (rows < 0).any() or (cols < 0).any():
            raise ValueError('Reference EAGG is outside the baseline domains.')
        np.add.at(frame.to_numpy(), (rows,cols), part.Value.to_numpy())
    allocation = pd.read_csv(package/'environmental_allocation.csv', keep_default_na=False, float_precision='round_trip')
    if allocation.duplicated(['Region','Parent','Account']).any():
        raise ValueError('Duplicate original physical budget.')
    max_error = 0.
    for row in allocation.itertuples(index=False):
        column = (row.Region,'Sector',row.Parent)
        actual = float(e.loc[row.Account,column])
        error = abs(actual-row.Budget)
        max_error = max(max_error,error)
        if not np.isclose(actual,row.Budget,atol=1e-10,rtol=1e-10):
            raise ValueError(f'Reference parent budget mismatch: {row.Region}/{row.Parent}/{row.Account}')
        # Restore the exact recorded pre-allocation budget, avoiding subtraction
        # and summation roundoff inherited from the previous child allocation.
        e.loc[row.Account,column] = row.Budget
    totals = e.sum(axis=1)+ey.sum(axis=1)
    expected = pd.Series(recovery['source_mass_by_account']).reindex(totals.index)
    if expected.isna().any() or not np.allclose(totals,expected,atol=1e-8,rtol=1e-10):
        raise ValueError('Recovered budgets do not preserve original physical source mass.')
    audit = dict(recovery)
    audit['reused_verified_export'] = dict(package=str(package), manifest_sha256=digest(manifest_path),
        files=hashes, method='Reaggregate EAGG children to original parents; restore audited exact parent budgets; retain original EY.',
        parent_budget_cells_checked=len(allocation), maximum_parent_reaggregation_error=max_error,
        mass_balance_error_by_account=(totals-expected).to_dict(), original_csv_zip_read=False)
    return e,ey,audit


class _RecoveredBaseline(FlowSource):
    def __init__(self, baseline, emissions, final_demand, audit):
        self.physical = {'E':emissions, 'EY':final_demand}
        self.audit = audit
        super().__init__(baseline)

    def read(self, name):
        return self.physical[name].copy() if name in self.physical else super().read(name)

    def provenance(self):
        result = super().provenance()
        result['complete_physical_budget_from_verified_export'] = self.audit['reused_verified_export']
        return result


def recalculate_from_export(database, baseline, reference_export, data_root, geography,
                            *, historical_usd_factor=None, conflicts='raise'):
    """Rebuild current allocations from a conserved earlier physical budget."""
    from database_disaggregation.environment import recalculate_extensions
    from database_disaggregation.environmental_sources import collect_template_observations, collect_historical_observations
    source = database if isinstance(database, FlowSource) else FlowSource(database)
    e, ey, audit = read_exported_extension_budget(baseline, reference_export)
    recovered = _RecoveredBaseline(baseline, e, ey, audit)
    observations, sources = collect_template_observations(source, data_root)
    if historical_usd_factor is not None:
        historical, details = collect_historical_observations(source, data_root, geography,
            usd_2017_to_2023=historical_usd_factor)
        observations = pd.concat([observations,historical], ignore_index=True)
        sources['files'].update(details['files'])
        sources['excluded'].extend(details['excluded'])
        sources['historical_intensity_assumption'] = details['historical_intensity_assumption']
    result = recalculate_extensions(source, recovered, observations, conflicts=conflicts)
    target = source.read('EY')
    result.final_demand = ey.reindex(index=target.index, columns=target.columns)
    if not np.isfinite(result.final_demand.to_numpy()).all():
        raise ValueError('Recovered final demand does not cover the current axes.')
    result.report.update(original_gtap_reconstruction=audit, source_collection=sources,
        final_demand_extensions='Recovered unchanged from a verified complete original-GTAP export.')
    return result
