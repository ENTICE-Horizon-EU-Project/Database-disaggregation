"""Source conflicts and incomplete coverage must not become adopted targets."""
import pytest

from database_disaggregation.reconciliation.extension_review import (
    compare_residual_budgets, observation_envelopes,
)


def test_duplicate_estimates_form_an_envelope_instead_of_being_added():
    observations = [dict(identifier='One', value=v, cell=str(i)) for i, v in enumerate([20., 30., 20.])]
    observations.append(dict(identifier='Two', value=4., cell='other'))
    result = observation_envelopes(observations, lambda name: [name], {'One': 'G', 'Two': 'G'})
    assert len(result['conflicts']) == 1
    assert result['by_model_region']['G']['lower'] == 24.
    assert result['by_model_region']['G']['upper'] == 34.
    assert len(result['conflicts'][0]['source_rows']) == 3


def test_national_aliases_are_resolved_before_deduplication():
    rows = [dict(identifier='Old name', value=2.), dict(identifier='New name', value=3.)]
    result = observation_envelopes(rows, lambda name: [name], {'N': 'G'},
                                   {'Old name': 'N', 'New name': 'N'})
    assert len(result['countries']) == 1 and len(result['conflicts']) == 1
    assert result['by_model_region']['G']['upper'] == 3.


def test_aggregate_observations_are_not_arbitrarily_distributed():
    with pytest.raises(ValueError, match='one mapped source region'):
        observation_envelopes([dict(identifier='Group', value=2.)], lambda _: ['A', 'B'],
                              {'A': 'G', 'B': 'G'})


def test_unknown_countries_remain_visible_without_becoming_zero_targets():
    def resolve(name):
        raise LookupError(name)
    row = dict(identifier='Unmapped country', value=222.4, cell='K61')
    result = observation_envelopes([row], resolve, {'R': 'G'})
    assert result['by_model_region'] == {}
    assert result['unresolved_observations'][0]['value'] == 222.4


def test_cost_valuation_conversion_uses_tonnes_to_kg_and_usd_to_musd():
    values = {'AMM': {'by_model_region': {'G': dict(lower=3., upper=4., observed_native_regions=['A'])}},
              'HYS': {'by_model_region': {'G': dict(lower=1000., upper=1000., observed_native_regions=['A'])}}}
    report = compare_residual_budgets({'G': 5., 'UNOBSERVED': 1.}, values, 2.13)
    row, missing = report['rows']
    assert row['known_lower_MUSD'] == pytest.approx(5.13)
    assert row['known_upper_MUSD'] == pytest.approx(6.13)
    assert row['lower_excess_MUSD'] == pytest.approx(.13)
    assert missing['known_lower_MUSD'] is None
    assert missing['observed_contributions'] == {'AMM': None, 'HYS': None}
    assert not row['full_output_coverage_certified']


@pytest.mark.parametrize('value', [0., -1., float('nan'), float('inf'), True])
def test_invalid_valuation_scenarios_are_rejected(value):
    with pytest.raises(ValueError, match='positive explicit'):
        compare_residual_budgets({}, {}, value)
