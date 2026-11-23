"""Review AMM/HYS inputs and current CHM capacity without running any solver."""
import argparse
from pathlib import Path

from database_disaggregation.reconciliation.extension_review import review_extension


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--checkpoint', type=Path, required=True)
    cli.add_argument('--data-root', type=Path, required=True)
    cli.add_argument('--geography', type=Path, required=True)
    cli.add_argument('--config', type=Path, default=Path(__file__).resolve().parents[1]/'config/amm-hys-review.json')
    cli.add_argument('--hys-valuation-scenario', type=float, action='append', required=True,
                     help='Hypothetical USD/kg conversion for capacity diagnostics only; repeat to compare scenarios.')
    cli.add_argument('--output', type=Path, required=True)
    args = cli.parse_args()
    report = review_extension(args.checkpoint, args.data_root, args.geography, args.config,
                              args.hys_valuation_scenario, args.output)
    for code, source in report['sources'].items():
        envelopes = report['observation_envelopes'][code]
        print(f"{code}: {len(source['observations'])} observations, {len(envelopes['countries'])} source regions, "
              f"{len(envelopes['conflicts'])} conflicts, {len(source['profiles'])} recipes, "
              f"{len(envelopes['unresolved_observations'])} unresolved country observations")
    for case in report['budget_scenarios']:
        failures = [row['region'] for row in case['rows'] if (row['lower_excess_MUSD'] or 0.) > 0.]
        print(f"HYS {case['hys_valuation_scenario_USD_per_kg']} USD/kg scenario: "
              f"known lower bounds exceed CHM output in {failures}")
    print('Review saved. No valuation adopted, targets prepared or optimization run.')
