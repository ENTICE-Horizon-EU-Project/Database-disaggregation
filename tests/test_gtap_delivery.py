"""The default exporter replaces the requested file using the agreed schema."""
import json

import numpy as np
import pandas as pd
import pytest

from database_disaggregation.core.benchmark import fingerprints
from database_disaggregation.environment import recalculate_extensions
from database_disaggregation.export.extension_budget import read_exported_extension_budget
from database_disaggregation.export.flows import FlowSource,digest
from database_disaggregation.export.gtap import export_gtap,read_gtap_export
from database_disaggregation.reporting.saved_gdx import export_saved_gdx
from test_gtap_export import fixture,observation


def test_default_saved_export_replaces_same_file_with_gtap_and_rebuilt_extensions(tmp_path):
    gt=pytest.importorskip('gams.transfer')
    database=fixture()
    baseline=fixture(('Parent','Stable'))
    result=recalculate_extensions(database,baseline,observation())
    root=tmp_path/'database'
    flows=root/'flows'
    flows.mkdir(parents=True)
    for name in ['Z','Y','V','VY','E','EY','X']:
        database.resolve(name).astype(float).to_parquet(flows/f'{name}.parquet')
    pd.concat(database.units).to_parquet(flows/'units.parquet')
    state={**database._intermediate_steps_state,'completed_sectors':['Child'],
           'files':{str(p.relative_to(root)):digest(p) for p in flows.iterdir()}}
    (root/'state.json').write_text(json.dumps(state))
    result=recalculate_extensions(FlowSource(root),baseline,observation())
    before=fingerprints(root)
    output=root/'same-shared-name.gdx'
    output.write_bytes(b'old incorrect export')
    with pytest.raises(FileExistsError):
        export_saved_gdx(root,output,environmental=result)
    report=export_saved_gdx(root,output,environmental=result,overwrite=True)
    assert report['format']=='entice-gtap-aggregate-v1'
    assert fingerprints(root)==before
    assert list(root.glob('*.gdx'))==[output]
    actual=gt.Container(output)
    assert actual.listParameters()==['VDBA','VFOB','VAGG','EAGG','XOUT']
    assert ('CO2','M ton') in actual['ext_unit'].toList()
    assert actual['VFOB'].domain_names==['comm','agt','reg','reg']
    restored=read_gtap_export(root,input_format='gdx')
    pd.testing.assert_frame_equal(restored['E'],result.emissions,check_exact=True)
    assert restored['E'].loc['CO2',('R1','Sector','Child')]==2.
    assert all(s['roundtrip_exact'] for s in report['symbols'].values())


def test_reused_budget_preserves_signed_mass_and_final_demand_and_rejects_tampering(tmp_path):
    pytest.importorskip('gams.transfer')
    baseline,database=fixture(('Parent','Stable')),fixture()
    baseline.resolve('E').loc['CO2',('R2','Sector','Stable')]=-.25
    result=recalculate_extensions(database,baseline,observation())
    result.final_demand=baseline.resolve('EY')
    mass=baseline.resolve('E').sum(axis=1)+baseline.resolve('EY').sum(axis=1)
    result.report['original_gtap_reconstruction']={'source_mass_preserved':True,'source_mass_by_account':mass.to_dict()}
    package=export_gtap(database,tmp_path/'reference',formats='gdx',environmental=result)
    pd.DataFrame([dict(Code=s,Parent='Parent' if s=='Child' else '',Status='added' if s=='Child' else 'original_gtap_sector',InGDX=True)
                  for s in ['Child','Parent','Stable']]).to_csv(package/'sector_catalogue.csv',index=False)
    (package/'verification.json').write_text(json.dumps(dict(exact_round_trip=True,original_extension_mass_preserved=True)))
    path=package/'manifest.json'
    manifest=json.loads(path.read_text())
    for name in ['sector_catalogue.csv','verification.json']:
        manifest['files'][name]=digest(package/name)
    path.write_text(json.dumps(manifest))
    e,ey,audit=read_exported_extension_budget(baseline,package)
    pd.testing.assert_frame_equal(e,baseline.resolve('E'),check_exact=True)
    pd.testing.assert_frame_equal(ey,baseline.resolve('EY'),check_exact=True)
    assert e.loc['CO2',('R2','Sector','Stable')]==-.25
    assert not audit['reused_verified_export']['original_csv_zip_read']
    with (package/'environmental_allocation.csv').open('a') as f:f.write('tampered')
    with pytest.raises(ValueError,match='Reference checksum failed'):
        read_exported_extension_budget(baseline,package)
