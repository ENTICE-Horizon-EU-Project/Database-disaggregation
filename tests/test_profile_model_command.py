"""Exercise enabled and disabled elapsed-time limits through the real driver."""
import json
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize(('limit','expected'),[(0,'completed'),(.05,'resource_stopped')])
def test_elapsed_limit_can_be_disabled_without_disabling_resource_monitoring(tmp_path,limit,expected):
    script=Path(__file__).resolve().parents[1]/'scripts/profile_model_command.py'
    record=tmp_path/'resources.json'
    result=subprocess.run([sys.executable,str(script),'--record',str(record),
        '--log',str(tmp_path/'run.log'),'--sample-seconds','.02',
        '--wall-limit-seconds',str(limit),'--',sys.executable,'-c','import time;time.sleep(.4)'],
        capture_output=True,text=True,timeout=10)
    state=json.loads(record.read_text())
    assert state['status']==expected, result.stdout+result.stderr
    assert state['wall_limit_seconds']==(limit or None)
    assert state['peak_rss_bytes']>0
    assert state['disk_reserve_gib']==8
    assert state['stop_reason']==('wall_time_limit' if limit else None)
    assert (result.returncode==0)==(limit==0)
