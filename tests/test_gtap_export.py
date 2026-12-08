"""Exchange round trips preserve signed flows, final accounts and independent X."""
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from database_disaggregation.environment import recalculate_extensions
from database_disaggregation.export.gtap import export_gtap, read_gtap_export


def fixture(sectors=('Parent', 'Child', 'Stable')):
    axis = pd.MultiIndex.from_product([['R1','R2'], ['Sector'], sectors], names=['Region','Level','Item'])
    demand = pd.MultiIndex.from_product([['R1','R2'], ['Consumption category'], ['HH','inv']], names=axis.names)
    n = len(axis)
    matrices = dict(Z=pd.DataFrame(np.arange(n*n).reshape(n,n)/7, index=axis, columns=axis),
        Y=pd.DataFrame(-.25,index=axis,columns=demand),
        V=pd.DataFrame([np.arange(n), -np.arange(n)],index=['Capital','Tax'],columns=axis),
        VY=pd.DataFrame(-.3,index=['Capital','Tax'],columns=demand),
        E=pd.DataFrame(99.,index=['CO2','energy'],columns=axis),
        EY=pd.DataFrame(.25,index=['CO2','energy'],columns=demand),
        X=pd.DataFrame(13.,index=axis,columns=['production']))
    units = {k:pd.DataFrame({'unit':[u]*len(items)},index=items) for k,items,u in
             [('Sector',sectors,'M USD'), ('Factor of production',['Capital','Tax'],'M USD')]}
    units['Satellite account'] = pd.DataFrame({'unit':['M ton','M toe']},index=['CO2','energy'])
    return SimpleNamespace(table_type='IOT', units=units, resolve=lambda n:matrices[n],
                           _intermediate_steps_state={'sector_parents':{'Child':'Parent'}, 'pending_recalculations':['E']})


@pytest.mark.parametrize('formats', [('csv',), ('gdx',), ('csv','gdx')])
def test_exchange_round_trip(tmp_path, formats):
    if 'gdx' in formats:
        pytest.importorskip('gams.transfer')
    database = fixture()
    exported = export_gtap(database,tmp_path/'exchange',formats=formats)
    for fmt in formats:
        for name, frame in read_gtap_export(exported, input_format=fmt).items():
            pd.testing.assert_frame_equal(frame, database.resolve(name), check_dtype=False, check_exact=True)
    manifest = json.loads((exported/'manifest.json').read_text())
    assert manifest['environmental_status'] == 'pending'
    assert manifest['independent_output']
    with pytest.raises(FileExistsError):
        export_gtap(database,exported,formats=formats)


def observation(quantity=2.):
    return pd.DataFrame([dict(Region='R1',Sector='Child',Account='CO2',Quantity=quantity,
                             Unit='M ton',Kind='total',Source='direct process measurement')])


def test_gdx_round_trip_uses_manifest_filename(tmp_path):
    pytest.importorskip('gams.transfer')
    database = fixture()
    exported = export_gtap(database, tmp_path/'exchange', formats='gdx')
    filename = 'database_20251119_61reg-128sec.gdx'
    (exported/'database.gdx').rename(exported/filename)
    manifest_path = exported/'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['files'][filename] = manifest['files'].pop('database.gdx')
    manifest_path.write_text(json.dumps(manifest))
    for name, frame in read_gtap_export(exported, input_format='gdx').items():
        pd.testing.assert_frame_equal(frame, database.resolve(name),
                                      check_dtype=False, check_exact=True)


def test_extensions_rebuild_from_original_budget_and_are_idempotent(tmp_path):
    baseline = fixture(('Parent','Stable'))
    database = fixture()
    result = recalculate_extensions(database,baseline,observation())
    assert result.emissions.loc['CO2',('R1','Sector','Child')] == 2.
    assert result.emissions.loc['CO2',('R1','Sector','Parent')] == 97.
    assert result.emissions.loc['CO2',('R2','Sector','Child')] == 0.
    assert result.emissions.loc['CO2',('R2','Sector','Parent')] == 99.
    assert result.emissions.loc['CO2',('R1','Sector','Stable')] == 99.
    assert database.resolve('E').iloc[0,0] == 99.
    exported = export_gtap(database,tmp_path/'exchange',formats='csv',environmental=result)
    pd.testing.assert_frame_equal(read_gtap_export(exported)['E'], result.emissions)
    assert result.report['parent_reaggregation_passed']
    database.resolve('E').iloc[:,:] = result.emissions
    repeated = recalculate_extensions(database,baseline,observation())
    pd.testing.assert_frame_equal(result.emissions,repeated.emissions)


def test_coefficients_use_saved_output_and_overbudget_observations_remain_auditable():
    database, baseline = fixture(), fixture(('Parent','Stable'))
    observed = observation(1.)
    observed['Kind'] = 'coefficient'
    result = recalculate_extensions(database,baseline,observed)
    assert result.emissions.loc['CO2',('R1','Sector','Child')] == 13.
    with pytest.raises(ValueError,match='exceed the parent budget'):
        recalculate_extensions(database,baseline,observation(100.))
    result = recalculate_extensions(database,baseline,observation(100.),conflicts='retain_parent')
    assert result.emissions.loc['CO2',('R1','Sector','Parent')] == 99.
    assert result.emissions.loc['CO2',('R1','Sector','Child')] == 0.
    assert result.observations.iloc[0].Quantity == 100.
    assert result.observations.iloc[0].Status == 'conflict_retained_in_parent'


def test_export_failure_is_atomic_and_detects_mutation(tmp_path):
    database = fixture()
    database.resolve('Z').iloc[0,0] = np.nan
    with pytest.raises(ValueError,match='finite'):
        export_gtap(database,tmp_path/'failed',formats='csv')
    assert list(tmp_path.iterdir()) == []
    database.resolve('Z').iloc[0,0] = 0.
    exported = export_gtap(database,tmp_path/'exchange',formats='csv')
    with (exported/'EAGG.csv').open('a') as stream:
        stream.write('changed')
    with pytest.raises(ValueError,match='changed'):
        read_gtap_export(exported)


def test_named_checkpoint_restores_codes_and_aligns_independent_axes(tmp_path):
    from database_disaggregation.export.flows import FlowSource, digest
    database = fixture()
    root = tmp_path/'checkpoint'
    flows = root/'database/flows'
    flows.mkdir(parents=True)
    state = dict(database._intermediate_steps_state,
                 residual_index_renames={'Parent':'Rest of Parent'}, files={})
    for name in ['Z','Y','V','VY','E','EY','X']:
        frame = database.resolve(name).copy()
        for axis in (0, 1):
            labels = frame.index if axis == 0 else frame.columns
            if not isinstance(labels, pd.MultiIndex):
                continue
            arrays = [labels.get_level_values(i) for i in range(labels.nlevels)]
            arrays[-1] = ['Rest of Parent' if v == 'Parent' else v for v in arrays[-1]]
            labels = pd.MultiIndex.from_arrays(arrays,names=labels.names)
            if axis == 0:
                frame.index = labels
            else:
                frame.columns = labels
        frame = frame.sort_index().sort_index(axis=1)
        frame.to_parquet(flows/f'{name}.parquet')
    units = pd.concat(database.units,names=['Type']).rename(index={'Parent':'Rest of Parent'},level=1)
    units.to_parquet(flows/'units.parquet')
    state['files'] = {str(p.relative_to(root)):digest(p) for p in flows.iterdir()}
    (root/'state.json').write_text(json.dumps(state))
    source = FlowSource(root)
    assert source.read('E').columns.equals(source.read('X').index)
    exported = export_gtap(source,tmp_path/'exchange',formats='csv')
    for name, frame in read_gtap_export(exported).items():
        pd.testing.assert_frame_equal(frame,database.resolve(name).sort_index().sort_index(axis=1), check_dtype=False)


def test_template_mass_conversion_combines_disjoint_components_and_audits_co2e(tmp_path):
    from openpyxl import Workbook
    from database_disaggregation.environmental_sources import collect_template_observations
    database = fixture(('Parent','SCI','Stable'))
    folder = tmp_path/'Data collection/Final'
    folder.mkdir(parents=True)
    path = folder/'Inventory_Manufacture of steel via BF-BOF with coke injection.xlsx'
    book = Workbook()
    sheet = book.active
    sheet.title = 'Unit process'
    for row in [(None,)*6+('GLOBAL',None), (None,)*6+('monetary',None),
                (None,)*6+(1.,'USD'), (None,)*8, (None,)*8,
                ('Emissions','CO2','CO2 emissions - Process',None,None,None,.002,'t'),
                ('Emissions','CO2','CO2 emissions - Combustion',None,None,None,3.,'kg'),
                ('Emissions','GHG','GHG GWP100',None,None,None,5.,'t CO2eq'),
                ('Energy','Natural gas','Natural gas',None,None,None,.041868,'GJ'),
                ('Energy','Internal gas','Gas products',None,None,'Internal recovered fuel',1.,'GJ')]:
        sheet.append(row)
    book.save(path)
    observed, audit = collect_template_observations(database,tmp_path)
    assert len(observed) == 4
    assert set(observed.loc[observed.Account == 'CO2', 'Quantity']) == {.005}
    assert set(observed.loc[observed.Account == 'energy', 'Quantity']) == {.001}
    assert set(observed.loc[observed.Account == 'energy', 'Unit']) == {'M toe'}
    assert len(audit['excluded']) == 2
    assert str(path) in audit['files']


def test_workflow_exports_recalculated_parquet_and_exchange_consistently(tmp_path):
    import mario
    from database_disaggregation import workflow
    from database_disaggregation.export.flows import FlowSource
    original = fixture()
    database = mario.Database(name='Exchange integration', table='IOT', units=original.units,
        **{n:original.resolve(n) for n in ['Z','Y','V','VY','E','EY']})
    database.matrices['baseline']['X'] = original.resolve('X').reindex(database.Z.index)
    database._intermediate_steps_state = original._intermediate_steps_state
    result = recalculate_extensions(database,fixture(('Parent','Stable')),observation())
    directory = workflow.export_database(database,tmp_path/'workflow',gtap_formats='csv',environmental=result)
    restored = workflow.load_database(directory)
    pd.testing.assert_frame_equal(restored.E,result.emissions)
    pd.testing.assert_frame_equal(read_gtap_export(directory/'gtap')['E'],result.emissions)
    assert FlowSource(restored).metadata['pending_recalculations'] == ['E']
    assert FlowSource(restored).metadata['sector_parents'] == {'Child':'Parent'}


def test_historical_intensity_uses_real_output_and_canonical_gas_labels(tmp_path):
    from database_disaggregation.core.geography import Geography
    from database_disaggregation.environmental_sources import collect_historical_observations
    database = fixture(('Parent','CEM','Stable'))
    database.units['Satellite account'].loc['PM2'] = ['M ton']
    database.units['Satellite account'].loc['cC4F8'] = ['M ton']
    folder = tmp_path/'Data collection/Raw data/ICCS/Purdue data on traditional cement'
    folder.mkdir(parents=True)
    (folder/'EMQO.CSV').write_text('!Header: EMQO, mmt\nEM,ACTS,REG,Value\nCO2,cem,r1,4\nPM2_5,cem,r1,0.02\nCC4F8,cem,r1,0\n')
    (folder/'OUTV.CSV').write_text('!Header: OUTV, 2017 mn USD\nREG,NEWSEC,Value\nr1,cem,10\n')
    observed, audit = collect_historical_observations(database,tmp_path,Geography({'R1':'R1'}),
                                                     usd_2017_to_2023=2.)
    quantities = observed.set_index('Account').Quantity
    assert quantities['CO2'] == .2
    assert quantities['PM2'] == .001
    assert quantities['cC4F8'] == 0.
    assert len(audit['files']) == 2


def test_run_allocates_observations_after_solving_with_inferred_parents(tmp_path):
    import mario
    if not hasattr(mario.Database,'build_split_model'):
        pytest.skip('Separated stages require the documented MARIO explicit-workflow checkout.')
    from database_disaggregation import workflow
    from test_workflow import small_database, OPTIONS
    from test_geography import inventory
    database = small_database()
    collection = tmp_path/'collection'
    collection.mkdir()
    inventory(collection/'A.xlsx',sector='A',outputs=(6.,6.,6.))
    inputs = workflow.prepare_inputs(collection,tmp_path/'prepared',database=database)
    observed = pd.DataFrame([dict(Region='R1',Sector='A',Account='CO2',Quantity=.1,
                                  Unit='tonne',Kind='total',Source='direct measurement')])
    exported = workflow.run(database,inputs,directory=tmp_path/'run',solver='CLARABEL',
        model_options={'split_model_options':OPTIONS},dashboard=False,gtap_formats='csv',
        environmental_observations=observed)
    restored = workflow.load_database(exported)
    assert restored.E.loc['CO2',('R1','Sector','A')] == .1
    assert restored.E.loc['CO2',('R1','Sector','Parent')] == .9
    assert (exported/'gtap/GSDFSRCxDST.csv').is_file()
