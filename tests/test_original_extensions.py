"""Original process and combustion records share one conserved physical account."""
from zipfile import ZipFile

import pandas as pd
import pytest

from database_disaggregation.environment import recalculate_extensions
from database_disaggregation.export.gtap import export_gtap, read_gtap_export
from database_disaggregation.original_extensions import read_original_extensions
from test_gtap_export import fixture, observation


def write_original(directory):
    directory.mkdir()
    records = [
        ('DOM','CO2','coal','Parent','R1','R1',2.),
        ('IMP','CO2','coal','Parent','R2','R1',1.),
        ('DOM','CO2','QO','Parent','TOT','R1',3.),
        ('DOM','CO2','QO','Parent','TOT','R1',.5),
        ('DOM','CO2','VA','Parent','Land','R1',.75),
        ('DOM','CO2','coal','HH','R1','R1',.5),
        ('DOM','CO2','QO','HH','TOT','R1',.25),
    ]
    pd.DataFrame(records,columns=['VAR','EM','COMM','AGT','SRC','DST','VALUE']).to_csv(directory/'GSDFEMI.csv',index=False)
    energy = [('DOM','coal','Parent','R1','R1',4.),('IMP','coal','Parent','R2','R1',1.),
              ('DOM','coal','HH','R1','R1',.7)]
    pd.DataFrame(energy,columns=['VAR','COMM','AGT','SRC','DST','VALUE']).to_csv(directory/'GSDFNRG.csv',index=False)
    return directory


@pytest.mark.parametrize('archive',[False,True])
def test_original_extensions_capture_production_records_and_all_final_users(tmp_path,archive):
    path = write_original(tmp_path/'csv')
    if archive:
        with ZipFile(tmp_path/'original.zip','w') as writer:
            for file in path.iterdir():
                writer.write(file,arcname=file.name)
        path = tmp_path/'original.zip'
    baseline = fixture(('Parent','Stable'))
    e,ey,audit = read_original_extensions(baseline,path,chunk_size=2)
    assert e.loc['CO2',('R1','Sector','Parent')] == 7.25
    assert e.loc['energy',('R1','Sector','Parent')] == 5.
    assert ey.loc['CO2',('R1','Consumption category','HH')] == .75
    assert ey.loc['energy',('R1','Consumption category','HH')] == .7
    assert audit['source_mass_preserved']
    assert audit['source_mass_by_account']['CO2'] == 8.
    assert audit['output_process_mass_by_account']['CO2'] == 4.5
    assert e.index.tolist().count('CO2') == 1
    assert e.loc['CO2',('R1','Sector','Stable')] == 0.


def test_recovered_parent_budget_removes_false_conflicts_and_exports_correct_ey(tmp_path):
    baseline, database = fixture(('Parent','Stable')), fixture()
    baseline.resolve('E').iloc[:,:] = 1.
    path = write_original(tmp_path/'original')
    with pytest.raises(ValueError,match='exceed the parent budget'):
        recalculate_extensions(database,baseline,observation())
    result = recalculate_extensions(database,baseline,observation(),original_gtap=path)
    assert result.emissions.loc['CO2',('R1','Sector','Parent')] == 5.25
    assert result.emissions.loc['CO2',('R1','Sector','Child')] == 2.
    assert result.report['conflicts'] == []
    assert result.observations.ReportedComponents.iloc[0].startswith('Unspecified')
    directory = export_gtap(database,tmp_path/'exchange',formats='csv',environmental=result)
    restored = read_gtap_export(directory)
    pd.testing.assert_frame_equal(restored['EY'],result.final_demand)
    assert restored['EY'].loc['CO2',('R1','Consumption category','HH')] == .75
    assert (directory/'emission_scope.json').is_file()
    assert result.report['co2']['downstream_disaggregation'].startswith('Maksym')


def test_nonzero_unrecognized_sources_fail_without_losing_mass(tmp_path):
    path = write_original(tmp_path/'original')
    emissions = pd.read_csv(path/'GSDFEMI.csv')
    emissions.loc[0,'SRC'] = 'UNKNOWN'
    emissions.to_csv(path/'GSDFEMI.csv',index=False)
    with pytest.raises(ValueError,match='Unassigned nonzero GTAP extension record'):
        read_original_extensions(fixture(('Parent','Stable')),path,chunk_size=2)


def test_partial_checkpoint_retains_failed_activities_in_the_parent(tmp_path):
    database = fixture()
    database._intermediate_steps_state['sector_parents']['Skipped'] = 'Parent'
    database._intermediate_steps_state['pending_sectors'] = ['Skipped']
    result = recalculate_extensions(database,fixture(('Parent','Stable')),observation())
    assert result.report['inactive_declared_children'] == ['Skipped']
    assert result.emissions.loc['CO2',('R1','Sector','Parent')] == 97.
    directory = export_gtap(database,tmp_path/'partial',formats='csv',environmental=result)
    import json
    manifest = json.loads((directory/'manifest.json').read_text())
    assert manifest['sector_status']['pending_sectors'] == ['Skipped']
    assert manifest['sector_status']['added_sectors'] == ['Child']
    assert 'Skipped' not in read_gtap_export(directory)['E'].columns.get_level_values(-1)


def test_signed_source_records_are_preserved(tmp_path):
    path = write_original(tmp_path/'original')
    emissions = pd.read_csv(path/'GSDFEMI.csv')
    emissions.loc[3,'VALUE'] = -.5
    emissions.to_csv(path/'GSDFEMI.csv',index=False)
    e,ey,audit = read_original_extensions(fixture(('Parent','Stable')),path,chunk_size=2)
    assert e.loc['CO2',('R1','Sector','Parent')] == 6.25
    assert audit['source_mass_by_account']['CO2'] == 7.
    assert audit['tables']['GSDFEMI.csv']['signed_negative_records_preserved'] == 1


def test_workflow_retains_recovered_final_demand_and_gdx_scope(tmp_path):
    import mario
    gt = pytest.importorskip('gams.transfer')
    from database_disaggregation import workflow
    source = fixture()
    database = mario.Database(name='Recovered original extensions',table='IOT',units=source.units,
        **{name:source.resolve(name) for name in ['Z','Y','V','VY','E','EY']})
    database.matrices['baseline']['X'] = source.resolve('X').reindex(database.Z.index)
    database._intermediate_steps_state = source._intermediate_steps_state
    result = recalculate_extensions(database,fixture(('Parent','Stable')),observation(),
                                     original_gtap=write_original(tmp_path/'original'))
    path = workflow.export_database(database,tmp_path/'database',environmental=result,
                                    gtap_formats=('csv','gdx'))
    restored = workflow.load_database(path)
    pd.testing.assert_frame_equal(restored.EY,result.final_demand)
    for fmt in ('csv','gdx'):
        pd.testing.assert_frame_equal(read_gtap_export(path/'gtap',input_format=fmt)['EY'],result.final_demand)
    container = gt.Container(path/'gtap/database.gdx')
    records = container['ext'].records
    assert records.loc[records.iloc[:,0]=='CO2','element_text'].str.contains('combustion').all()
    assert len(records.loc[records.iloc[:,0]=='CO2']) == 1
