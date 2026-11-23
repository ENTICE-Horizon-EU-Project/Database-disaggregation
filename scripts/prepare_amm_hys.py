"""Prepare and verify a two-activity extension of the accepted 61-region checkpoint."""
import argparse
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED
from xml.etree import ElementTree as E

import pandas as pd

from database_disaggregation.core.paths import PROJECT_ROOT
from database_disaggregation.reconciliation.additional_sectors import prepare_additional
from database_disaggregation.reconciliation.hydrogen_ammonia import ExtensionSources, extension_cost_profiles
from database_disaggregation.reconciliation.policy import load_policy


def retain_original_cell_payload(source,generated,destination):
    """Avoid changing completed-sector fingerprints through float reserialization.

    Only the old cell values/formulas are restored, at their original positions
    in the appended tables. Newly generated records and inventory sheets remain.
    """
    ns={'m':'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
        'r':'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}
    from posixpath import normpath
    def sheet_parts(z):
        rels={x.get('Id'):x.get('Target') for x in E.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
        result={}
        for x in E.fromstring(z.read('xl/workbook.xml')).find('m:sheets',ns):
            target=rels[x.get('{'+ns['r']+'}id')]
            result[x.get('name')]=target.lstrip('/') if target.startswith('/') else normpath('xl/'+target)
        return result
    changed=[]
    with ZipFile(source) as old,ZipFile(generated) as new,ZipFile(destination,'w',ZIP_DEFLATED) as out:
        oldparts,newparts=sheet_parts(old),sheet_parts(new)
        assert 'xl/sharedStrings.xml' not in old.namelist(),'Expected original inline-string source'
        updates={}
        for name,part in oldparts.items():
            if name not in newparts or name=='DB units':continue
            before=E.fromstring(old.read(part));after=E.fromstring(new.read(newparts[name]))
            lookup={x.get('r'):x for x in after.findall('.//m:c',ns)}
            parents={child:parent for parent in after.iter() for child in parent}
            for cell in before.findall('.//m:c',ns):
                if cell.get('r') not in lookup:
                    # Blank source formatting cells must not create records.
                    if len(cell)==0:continue
                    raise ValueError(f'Old populated coordinate disappeared: {name}!{cell.get("r")}')
                target=lookup[cell.get('r')]
                style=target.get('s')
                restored=deepcopy(cell)
                if style is not None:restored.set('s',style)
                else:restored.attrib.pop('s',None)
                parent=parents[target]
                index=list(parent).index(target)
                parent.remove(target)
                parent.insert(index,restored)
            updates[newparts[name]]=E.tostring(after,encoding='UTF-8',xml_declaration=True)
            changed.append(name)
        for name in new.namelist():out.writestr(name,updates.get(name,new.read(name)))
    return len(changed)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--checkpoint',type=Path,required=True)
    cli.add_argument('--data-root',type=Path,required=True)
    cli.add_argument('--output',type=Path,required=True)
    args=cli.parse_args()
    checkpoint=args.checkpoint.resolve();data=args.data_root.resolve();root=args.output.resolve()
    state=json.loads((checkpoint/'state.json').read_text())
    if state['format']!='mario-sector-steps-v1' or len(state['completed_sectors'])!=69:
        raise ValueError('Expected the exact accepted precursor of the canonical 68-activity result')
    rules={
        'HYS':dict(name='Manufacture of hydrogen via steam reforming',declared_parent='CHM',
            output_source=dict(kind='template',file='Inventory_Manufacture of hydrogen via steam reforming.xlsx',
                column='K',factor=1.,expected_headers=['2023 Value','MUSD'],
                assumption='Owner-selected equal-HYE-unit-value scenario, allocated completely over 29 country weights; unlisted countries have no allocation, not measured zero emissions or output.')),
        'AMM':dict(name='Manufacture of ammonia',declared_parent='CHM',
            output_source=dict(kind='template',file='../Raw data/ICCS/02 Ammonia/Inventory_Manufacture of ammonia.xlsx',
                column='K',factor=1.,expected_headers=['2023 Value','MUSD'],
                assumption='Reported monetary series uses 400 USD/t. Conflicting repeated estimates retained as weighted soft observations, never added. Physical NH3 versus nitrogen-content lineage remains uncertified; no inferred conversion is applied.')),
    }
    prepare_additional(root,data,checkpoint,rules,matching=PROJECT_ROOT/'data/GTAP12_matching.xlsx',
        geography_file=PROJECT_ROOT/'data/geographies/gtap-models-compatible.json',
        source_factory=ExtensionSources,profile_reader=extension_cost_profiles)
    policy,_=load_policy()
    policy=deepcopy(policy)
    policy.update(id='entice-amm-hys-incremental-20261123',require_all_sectors=False,overlap_groups=[],sectors=rules)
    (root/'policy.json').write_text(json.dumps(policy,indent=2)+'\n')
    trades=pd.read_excel(root/'add_sectors.xlsx',sheet_name='Trades')
    audit=trades.rename(columns={'Sector_from':'sector','Region_from':'origin','Region_to':'destination'})
    audit['source_kind']='imputed'
    audit[['sector','origin','destination','source_kind']].to_csv(root/'trades_audit.csv',index=False)

    # Keep all historical inputs and their fingerprints in the continued plan.
    trial=json.loads((checkpoint/'diagnostics/trial.json').read_text())
    oldfile=Path(trial['source_workbook'])
    if hashlib.sha256(oldfile.read_bytes()).hexdigest()!=trial['source_workbook_sha256']:
        raise ValueError('The exact historical execution workbook changed')
    from mario.ops.add_sector_workbook import load_add_sector_workbook_input,merge_add_sector_workbooks
    from mario.ops.add_sector_steps import write_workbook_payload,_fingerprint,validate_plan
    old=load_add_sector_workbook_input(oldfile,table='IOT',read_inventories=True,split=True)[0]
    new=load_add_sector_workbook_input(root/'add_sectors.xlsx',table='IOT',read_inventories=True,split=True)[0]
    renames={name:'EXT_'+name for name in new.inventories_by_sheet}
    master=new.master_sheet.copy();master['Inventory sheet']=master['Inventory sheet'].map(renames)
    new=replace(new,master_sheet=master,inventories_by_sheet={renames[k]:v for k,v in new.inventories_by_sheet.items()},intermediate_steps=None)
    plan={**old.intermediate_steps,'Additional HYS':['HYS'],'Additional AMM':['AMM']}
    combined=merge_add_sector_workbooks([replace(old,intermediate_steps=None),new])
    combined=replace(combined,intermediate_steps=plan)
    generated=root/'combined-generated.xlsx'
    write_workbook_payload(combined,generated)
    final=root/'combined-add-sectors.xlsx'
    retained=retain_original_cell_payload(oldfile,generated,final)
    checked=load_add_sector_workbook_input(final,table='IOT',read_inventories=True,split=True)[0]
    differences=[s for s in state['completed_sectors'] if _fingerprint(checked,s)!=state['sector_fingerprints'][s]]
    if differences:raise ValueError(f'Completed input fingerprints changed: {differences}')
    old_codes=set(old.master_sheet.Sector)|set(state['sector_parents'].values())
    validate_plan(checked,old_codes,completed=state['completed_sectors'])
    outputs=checked.split_info['Total outputs']
    totals=outputs.loc[outputs.Sector.isin(rules)].groupby('Sector').Quantity.sum().to_dict()
    caprows=[]
    for line in (root/'audit/changes.jsonl').read_text().splitlines():
        entry=json.loads(line)
        if entry['rule']=='joint_parent_output_cap' and entry['factor']<1-1e-10:caprows.append(entry)
    report=dict(status='ready',source_checkpoint=str(checkpoint),combined_workbook=str(final),
        completed_fingerprints_checked=len(state['completed_sectors']),all_exact_matches=True,
        original_worksheet_payloads_retained=retained,source_rules=rules,prepared_output_MUSD=totals,
        capped_output_rows=caprows,pending_groups=['HYS','AMM'],model_run=False)
    (root/'extension-preparation.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
