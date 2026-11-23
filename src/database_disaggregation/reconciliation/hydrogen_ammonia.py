"""Explicit source adapter for the authorised incremental AMM/HYS run.

Original workbooks remain immutable. Monetary HYS is the owner-selected
equal-HYE-unit-value scenario. AMM uses its reported MUSD, without inferring
a nitrogen-to-ammonia mass conversion from unverified source lineage.
"""
from collections import defaultdict
import math
from pathlib import Path

from .sources import Sources
from database_disaggregation.core.registry import Registry

ALIASES = {'Iran':'IRN','Turkey':'TUR','Russia':'RUS','United Kingdom':'GBR',
           'United States':'USA','Venezuela':'VEN','Turkmenistan':'XSU'}


def source_observations(records, resolve, regions, *, allocated_world=False):
    """Retain conflicting estimates as soft, inclusive one-country totals."""
    grouped = defaultdict(list)
    for record in records:
        name = record['identifier'].strip()
        code = resolve(ALIASES.get(name,name))
        if len(code)!=1 or code[0] not in regions:
            raise ValueError(f'Expected one supported native country: {name}')
        value = float(record['value'])
        if not math.isfinite(value) or value<0:
            raise ValueError(f'Invalid monetary production for {name}')
        grouped[code[0]].append({**record,'value':value})
    result=[]
    for code, rows in grouped.items():
        values={r['value'] for r in rows}
        if len(values)==1:
            result.append(dict(members=[code],value=rows[0]['value'],identifier=code,
                source=[r['source'] for r in rows],state='reported_or_derived_monetary',
                kind='direct',confidence=1.))
        else:
            if allocated_world:
                raise ValueError(f'Conflicting country weights in allocated HYS: {code}')
            for row in rows:
                result.append(dict(members=[code],value=row['value'],identifier=code,
                    source=row['source'],state='conflicting_estimate_retained',kind='cluster',
                    confidence=1./len(rows)))
    if allocated_world:
        # This source already distributes the entire world value. Additional
        # missing-country imputation would silently exceed that chosen budget.
        for code in regions:
            if code not in grouped:
                result.append(dict(members=[code],value=0.,identifier=code,source='HYS allocated-world convention',
                    state='unallocated_scenario_zero_not_measured_zero',kind='direct',confidence=1.))
    return result


class ExtensionSources(Sources):
    def observations(self, sector, parent):
        rule=self.policy['sectors'][sector]['output_source']
        path=self.paths['partner_templates']/rule['file']
        book=self.audit.workbook(path,role='incremental_activity_source')
        try:
            sheet=book['Total production']
            if (sheet['K1'].value,sheet['K2'].value)!=('2023 Value','MUSD'):
                raise ValueError(f'{sector}: expected the explicit 2023 MUSD column K')
            records=[]
            for rowno,row in enumerate(sheet.iter_rows(min_row=3,max_col=11,values_only=True),3):
                if row[0] is None or row[10] is None:continue
                records.append(dict(identifier=str(row[0]),value=row[10],
                    source=f'{path}:Total production!K{rowno}'))
            def resolve(name):
                if name in self.native.regions:return [name]
                return self.registry.members(name)
            result=source_observations(records,resolve,self.native.regions,allocated_world=sector=='HYS')
            for row in result:
                self.audit.record('incremental_output_observation',kind='source',sector=sector,
                    observation_kind=row['kind'],**{k:v for k,v in row.items() if k!='kind'},
                    assumption=rule['assumption'])
            return result
        finally:book.close()


def mapped_cost_rows(code, table):
    """Read every populated HYS column, including the adjacent country block."""
    labels = ({6:('Sector','natural gas'),7:('Sector','variable O&M'),8:('Sector','electricity'),
               9:('Primary_input','capital'),10:('Primary_input','fixed O&M')}
              if code=='AMM' else
              {6:('Sector','natural gas'),7:('Primary_input','CO2 costs'),
               8:('Primary_input','CAPEX'),9:('Primary_input','OPEX')})
    for row,(kind,label) in labels.items():
        if tuple(table[row-1][:2])!=(kind,label):
            raise ValueError(f'{code}: cost component identity changed in row {row}')
    mappings = ({6:('Sector','GAS'),7:('Sector','OBS'),8:('Sector','ELE'),
                 9:('Factor of production','Capital'),10:('Factor of production','Labor')}
                if code=='AMM' else
                {6:('Sector','GAS'),7:('Factor of production','Tax'),
                 8:('Factor of production','Capital'),9:('Factor of production','Labor')})
    profiles={}
    for column in range(6,max(len(row) for row in table)):
        values=[table[r-1][column] if column<len(table[r-1]) else None for r in mappings]
        if all(x is None for x in values):continue
        name=table[0][column]
        if not isinstance(name,str) or name in profiles:
            raise ValueError(f'{code}: absent or repeated cost-profile label in column {column+1}')
        if any(isinstance(x,bool) or not isinstance(x,(float,int)) or not math.isfinite(x) or x<0 for x in values):
            raise ValueError(f'{code}/{name}: incomplete or invalid cost-share recipe')
        total=math.fsum(values)
        if abs(total-1)>0.01:
            raise ValueError(f'{code}/{name}: recipe is not consistent with collected cost shares: {total}')
        profiles[name]=[dict(Quantity=float(value),Unit='M USD',Input=table[r-1][1],
            **{'Item type':kind,'DB Item':item,'DB Region':'GLOBAL' if kind=='Sector' else None,
               'Change type':'Update'}) for (r,(kind,item)),value in zip(mappings.items(),values)]
    if not profiles:raise ValueError(f'{code}: no usable cost-share profiles')
    return profiles


def extension_cost_profiles(path,code,native,geography,existing,historical_parents,rules,audit):
    book=audit.workbook(path,role='incremental_cost_shares')
    try:
        maxrow=10 if code=='AMM' else 9
        table=list(book['Unit process'].iter_rows(max_row=maxrow,values_only=True))
        profiles=mapped_cost_rows(code,table)
        registry=Registry.load()
        membership={}
        for name,profile in profiles.items():
            membership[name]=list(native.regions) if name=='GLOBAL' else registry.members(ALIASES.get(name,name))
            audit.record('incremental_cost_mapping',kind='profile_source',sector=code,profile=name,
                source=str(path),original_row_sum=sum(r['Quantity'] for r in profile),rows=profile,
                assumption=('Source entries interpreted as USD/USD cost shares; natural gas -> GAS, electricity -> ELE, '
                'variable O&M -> business services OBS, capital/CAPEX -> Capital, fixed O&M/OPEX -> Labor, '
                'CO2 costs -> Tax. These are explicit modelling mappings, not observed decompositions. '
                'The existing monetary-profile projection balances rounding deviations; original cells remain unchanged.'))
        return profiles,membership,{},{}
    finally:book.close()
