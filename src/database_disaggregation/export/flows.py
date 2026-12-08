"""Read saved flows and their provenance without reconstructing independent X."""
import hashlib
import json
from pathlib import Path

import pandas as pd

from database_disaggregation.core.residual_labels import restore_frame_codes


def digest(path):
    with Path(path).open('rb') as stream:
        result = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
        return result.hexdigest()


class FlowSource:
    """A MARIO database, explicit export, checkpoint or native flow directory."""

    def __init__(self, source):
        self.database = None
        self.root = None
        self.metadata = {}
        self.verified = {}
        self.implicit_zeros = set()
        if isinstance(source, (str, Path)):
            self.root = Path(source).expanduser().resolve()
            self.directory = next((p for p in (self.root/'flows', self.root/'database/flows', self.root)
                                   if (p/'X.parquet').is_file()), None)
            if self.directory is None:
                raise FileNotFoundError(f'No saved flows with independent X in {self.root}')
            manifest = next((p for p in (self.root/'state.json', self.root/'run.json') if p.is_file()), None)
            if manifest is not None:
                self.metadata = json.loads(manifest.read_text())
            self.renames = self.metadata.get('residual_index_renames', {})
            if len(set(self.renames.values())) != len(self.renames):
                raise ValueError('Non-invertible residual sector names.')
            units = self.read('units')
            self.units = {kind: part.droplevel(0) for kind, part in units.groupby(level=0, sort=False)}
            if self.renames:
                self.units['Sector'] = self.units['Sector'].rename(
                    index={v:k for k,v in self.renames.items()})
        else:
            if source.table_type != 'IOT':
                raise ValueError('GTAP export requires an IOT database.')
            self.database = source
            self.units = source.units
            self.renames = {}
            self.metadata = dict(getattr(source, '_intermediate_steps_state', {})
                                 or getattr(source, '_export_manifest', {}) or {})
            if not self.metadata:
                options = getattr(source, '_last_split_model_options', {}) or {}
                self.metadata = {'pending_recalculations': ['E'] if options.get('defer_satellite_recalculation') else []}
            master = getattr(source, 'add_sectors_master', None)
            if 'sector_parents' not in self.metadata and master is not None:
                parent_columns = [c for c in master if str(c).startswith('Parent Sector')]
                if 'Sector' in master and len(parent_columns) == 1:
                    pairs = master[['Sector', parent_columns[0]]].dropna().drop_duplicates()
                    if pairs['Sector'].duplicated().any():
                        raise ValueError('Inconsistent parents in the sector master.')
                    self.metadata['sector_parents'] = dict(pairs.itertuples(index=False, name=None))

    def read(self, name):
        if self.database is not None:
            return self.database.resolve(name).copy()
        path = self.directory/f'{name}.parquet'
        relative = str(path.relative_to(self.root))
        if name in ('VY', 'EY') and not path.is_file() and relative not in self.metadata.get('files', {}):
            self.implicit_zeros.add(name)
            return pd.DataFrame(0., index=self.read(name[0]).index, columns=self.read('Y').columns)
        if path not in self.verified:
            actual = digest(path)
            expected = self.metadata.get('files', {}).get(relative)
            if expected is not None and actual != expected:
                raise ValueError(f'Saved flow changed: {relative}')
            self.verified[path] = actual
        frame = pd.read_parquet(path)
        if name != 'units' and self.renames:
            frame = restore_frame_codes(frame, self.renames)
        return frame.sort_index().sort_index(axis=1)

    def provenance(self):
        return {'source': str(self.root) if self.root else 'in_memory',
                'sha256': {str(p.relative_to(self.root)):v for p,v in self.verified.items()},
                'implicit_zero_matrices': sorted(self.implicit_zeros)}
