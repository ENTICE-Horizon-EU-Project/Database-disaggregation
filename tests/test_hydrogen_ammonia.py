import pytest
from database_disaggregation.reconciliation.hydrogen_ammonia import source_observations, mapped_cost_rows

def test_conflicts_are_not_added_or_selected():
    rows=[dict(identifier='A',value=x,source=f's{x}') for x in (800.,906.8)]
    result=source_observations(rows,lambda _:['AAA'],['AAA'])
    assert [r['value'] for r in result]==[800.,906.8]
    assert all(r['kind']=='cluster' and r['confidence']==.5 for r in result)

def test_allocated_world_does_not_create_extra_missing_country_output():
    rows=[dict(identifier='A',value=100.,source='s')]
    result=source_observations(rows,lambda _:['AAA'],['AAA','BBB'],allocated_world=True)
    assert sum(r['value'] for r in result)==100.
    assert result[-1]['state']=='unallocated_scenario_zero_not_measured_zero'
    with pytest.raises(ValueError):
        source_observations(rows+[dict(identifier='A',value=110.,source='s2')],lambda _:['AAA'],['AAA'],allocated_world=True)

def test_adjacent_hys_country_columns_are_all_retained():
    table=[[None]*9 for _ in range(9)]
    for row,label,kind in [(5,'natural gas','Sector'),(6,'CO2 costs','Primary_input'),
                           (7,'CAPEX','Primary_input'),(8,'OPEX','Primary_input')]:
        table[row][0:2]=[kind,label]
    for col,name in [(6,'Austria'),(7,'Belgium'),(8,'Bulgaria')]:
        table[0][col]=name
        for r,value in zip(range(5,9),[.75,.15,.075,.025]):table[r][col]=value
    profiles=mapped_cost_rows('HYS',table)
    assert list(profiles)==['Austria','Belgium','Bulgaria']
    assert [r['DB Item'] for r in profiles['Austria']]==['GAS','Tax','Capital','Labor']
    table[5][7]=3.
    with pytest.raises(ValueError):mapped_cost_rows('HYS',table)
