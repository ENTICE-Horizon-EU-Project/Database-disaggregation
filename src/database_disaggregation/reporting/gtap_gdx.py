"""Publish the agreed GTAP aggregate schema at an explicit GDX path."""
from datetime import datetime,timezone
import gc,json,os,tempfile
from pathlib import Path

import pandas as pd

from database_disaggregation.core.benchmark import fingerprints
from database_disaggregation.core.paths import PROJECT_ROOT,project_data_root
from database_disaggregation.export.flows import FlowSource,digest
from database_disaggregation.export.gtap import export_gtap,read_gtap_export


def export_saved_gtap_gdx(database,output=None,*,environmental=None,system_directory=None,
                           overwrite=False,baseline=None,reference_export=None,data_root=None,
                           geography=None,historical_usd_factor=None,conflicts=None):
    """Verify all seven matrices, then replace the requested file atomically.

    Pending source E requires a complete original budget and observed child
    allocations. It is never silently omitted from a GTAP delivery.
    """
    database=Path(database).resolve()
    output=Path(output or database/'database.gdx').resolve()
    sidecar=output.with_suffix('.gdx.json')
    if output.suffix.lower()!='.gdx' or output.is_relative_to(database/'flows'):
        raise ValueError('Choose a .gdx destination outside source flows.')
    if not overwrite and (output.exists() or sidecar.exists()):
        raise FileExistsError('GDX export exists; pass --overwrite to replace the same file.')
    before=fingerprints(database)
    source=FlowSource(database)
    if environmental is None and 'E' in source.metadata.get('pending_recalculations',[]):
        from database_disaggregation.core.geography import Geography
        from database_disaggregation.export.extension_budget import recalculate_from_export
        config_path=PROJECT_ROOT/'config/gtap-export.json'
        config=json.loads(config_path.read_text()) if config_path.exists() else {}
        root=Path(data_root) if data_root is not None else project_data_root(required=True)
        def resolve(value,key):
            value=value or config.get(key)
            if not value:raise ValueError(f'GTAP environmental reconstruction requires {key}.')
            path=Path(value)
            return path if path.is_absolute() else root/path
        baseline=resolve(baseline,'baseline')
        reference_export=resolve(reference_export,'reference_export')
        geography=geography or config.get('geography')
        mapping=geography if isinstance(geography,Geography) else Geography.read(resolve(geography,'geography'))
        environmental=recalculate_from_export(source,baseline,reference_export,root,mapping,
            historical_usd_factor=historical_usd_factor if historical_usd_factor is not None else config.get('historical_usd_factor'),
            conflicts=conflicts or config.get('conflicts','raise'))
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.gtap-export-',dir=output.parent) as folder:
        package=Path(folder)/'package'
        export_gtap(source,package,formats=('gdx',),environmental=environmental,system_directory=system_directory)
        print('Verify GTAP GDX: read back all seven matrices exactly.',flush=True)
        loaded=read_gtap_export(package,input_format='gdx')
        checks={}
        for name in list(loaded):
            expected=(environmental.emissions if environmental is not None and name=='E' else
                      environmental.final_demand if environmental is not None and name=='EY' and environmental.final_demand is not None else
                      source.read(name))
            pd.testing.assert_frame_equal(loaded[name],expected,check_exact=True)
            checks[name]=dict(roundtrip_exact=True,shape=list(expected.shape))
            del loaded[name],expected
            gc.collect()
        if fingerprints(database)!=before:raise ValueError('Source database changed during GTAP export.')
        manifest=json.loads((package/'manifest.json').read_text())
        if output.name!='database.gdx':
            (package/'database.gdx').rename(package/output.name)
            manifest['files'][output.name]=manifest['files'].pop('database.gdx')
        verification=dict(format='entice-gtap-delivery-verification-v1',formats=['gdx'],
            matrices=list(checks),matrix_checks=checks,exact_round_trip=True,
            source_flows_unchanged=True,model_rerun=False,
            original_extension_mass_preserved=bool(environmental and environmental.report.get('parent_reaggregation_passed')))
        (package/'verification.json').write_text(json.dumps(verification,indent=2)+'\n')
        sectors=json.loads((package/'sets.json').read_text())['comm']
        parents=source.metadata.get('sector_parents',{})
        pd.DataFrame([dict(Code=s,Name=s,Parent=parents.get(s,''),
            Status='added' if s in parents else 'residual_parent' if s in parents.values() else 'original_gtap_sector',InGDX=True)
            for s in sectors]).to_csv(package/'sector_catalogue.csv',index=False)
        for name in ['verification.json','sector_catalogue.csv']:
            manifest['files'][name]=digest(package/name)
        (package/'manifest.json').write_text(json.dumps(manifest,indent=2,allow_nan=False)+'\n')
        sets=json.loads((package/'sets.json').read_text())
        report=dict(format='entice-gtap-aggregate-v1',schema='GTAP aggregate exchange',
            generated_at=datetime.now(timezone.utc).isoformat(),database=str(database),output=str(output),
            output_sha256=digest(package/output.name),source_sha256=before,source_flows_unchanged=True,
            model_rerun=False,preprocessing_rerun=False,monetary_unit='M USD',co2=manifest['co2'],
            dimensions={k:len(v) for k,v in sets.items()},added_sectors=len(manifest['sector_status']['added_sectors']),
            environmental_status=manifest['environmental_status'],pending_recalculations=manifest['pending_recalculations'],
            symbols={name:dict(domains=keys,roundtrip_exact=True,nonzero_records=manifest['record_counts'][name])
                     for name,keys in manifest['symbols'].items()},verification='verification.json',manifest='manifest.json')
        (package/sidecar.name).write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
        # Publish exactly the requested name. Temporary data are removed on exit.
        os.replace(package/output.name,output)
        for path in package.iterdir():os.replace(path,output.parent/path.name)
    print(f'Published GTAP GDX: {output}',flush=True)
    return report
