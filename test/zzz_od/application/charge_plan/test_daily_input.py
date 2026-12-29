"""用真实前台点击链检查移动后、按下前的日常补电许可。窗口和系统输入全部替换。"""
from contextlib import nullcontext
from pathlib import Path
from types import MethodType, SimpleNamespace

import numpy as np
import pytest

from one_dragon.base.controller import pc_controller_base
from one_dragon.base.geometry.point import Point
from one_dragon.base.operation.operation import Operation
from one_dragon.base.operation.operation_round_result import (
    OperationRoundResult,
    OperationRoundResultEnum,
)
from one_dragon.utils import os_utils
from zzz_od.application.charge_plan.charge_plan_run_record import ChargePlanRunRecord
from zzz_od.application.charge_plan.daily_charge import DailyCharge
from zzz_od.operation import deploy
from zzz_od.operation.restore_charge import RestoreCharge


@pytest.mark.parametrize('action', ['restore', 'deploy'])
@pytest.mark.parametrize('event', [
    'sent', 'stop', 'pause', 'resume', 'instance', 'day', 'progress', 'window', 'background',
    'memory', 'disk', 'down', 'up', 'binding', 'task', 'authorization',
])
def test_final_daily_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str, event: str,
) -> None:
    """只撤销明确未发的单据。按下后异常保留待核记录，换单时保留新单。"""
    day = '20990101'
    monkeypatch.setattr(os_utils, 'get_work_dir', lambda: str(tmp_path))
    monkeypatch.setattr(ChargePlanRunRecord, 'get_current_dt', lambda self: day)
    record = ChargePlanRunRecord(1, 4)
    record.daily_dt, record.daily_left, record.daily_cost = day, 60, 20
    record.daily_challenge, record.daily_resources = True, (20, 40, 1)
    record.daily_charge = DailyCharge.plan((7, 53, 1), 20) if action == 'restore' else None
    record.challenge_config = SimpleNamespace(daily_charge_only=True)
    run = SimpleNamespace(
        current_app_id='charge_plan', current_instance_idx=1, is_context_stop=False, is_context_pause=False,
        get_run_record=lambda *a, **kw: record,
    )
    events = []
    key = 'daily_' + action
    changed = None

    def move(*_):
        nonlocal day, changed
        events.append('move')
        if event == 'stop':
            run.is_context_stop = True
        elif event == 'pause':
            run.is_context_pause = True
        elif event == 'resume':
            op.pause_start_time += 1
        elif event == 'instance':
            ctx.current_instance_idx = 2
        elif event == 'day':
            day = '20990102'
        elif event == 'progress':
            record.daily_left = 40
        elif event == 'binding':
            other = ChargePlanRunRecord(1, 4)
            run.get_run_record = lambda *a, **kw: other
        elif event == 'task':
            run.current_app_id = 'coffee'
        elif event == 'authorization' and action == 'restore':
            record.daily_charge = DailyCharge.plan((7, 53, 1), 20)
        elif event in ('memory', 'disk'):
            changed = {**record.get(key), 'expected': [19, 37, 1]}
            writer = record if event == 'memory' else ChargePlanRunRecord(1, 4)
            writer.update(key, changed)

    def signal(name):
        events.append(name)
        if name == event:
            raise OSError(name)

    mouse = SimpleNamespace(
        PRIMARY='left', SECONDARY='right', moveTo=move,
        mouseDown=lambda **kw: signal('down'), mouseUp=lambda **kw: signal('up'),
    )
    monkeypatch.setattr(pc_controller_base, 'pyautogui', mouse)
    monkeypatch.setattr(pc_controller_base, 'time', SimpleNamespace(sleep=lambda *_: None))
    monkeypatch.setattr(pc_controller_base, 'owned_foreground_click',
                        lambda *_: nullcontext(lambda: event != 'window' or not events))
    frame = np.zeros((4, 4, 3), dtype=np.uint8)
    ctrl = SimpleNamespace(
        background_mode=event == 'background', screenshot=lambda **kw: (0, frame),
        game_win=SimpleNamespace(game2win_pos=lambda p: p, get_hwnd=lambda: 1, active=lambda: None),
        _background_click=lambda *a: pytest.fail('日常严格动作不应改发后台按键'),
    )
    for name in ('click', '_foreground_click'):
        setattr(ctrl, name, MethodType(getattr(pc_controller_base.PcControllerBase, name), ctrl))
    point = Point(1, 1)
    area = SimpleNamespace(pc_alt=False, gamepad_key=None, center=point, is_text_area=False, is_template_area=False)
    ctx = SimpleNamespace(
        controller=ctrl, current_instance_idx=1, run_context=run, ocr=SimpleNamespace(run_ocr=lambda *_: {}),
        screen_loader=SimpleNamespace(get_area=lambda *_: area),
    )
    op = SimpleNamespace(
        ctx=ctx, record=record, pause_start_time=0, node_clicked=False, last_screenshot=frame,
        config=record.challenge_config, is_after_battle_retry=False, _daily_button=lambda *_: point,
        _get_amount_by_area=lambda *_: 1, _quick_use_matches=lambda *a, **kw: True,
        update_screen_after_operation=lambda *_: None,
    )
    for name, value in (('round_fail', OperationRoundResultEnum.FAIL), ('round_retry', OperationRoundResultEnum.RETRY),
                        ('round_success', OperationRoundResultEnum.SUCCESS)):
        setattr(op, name, lambda *a, result=value, **kw: OperationRoundResult(result))
    if action == 'restore':
        for name in ('_can_confirm_daily', '_same_daily_session', 'check_reserved_confirmation'):
            setattr(op, name, MethodType(getattr(RestoreCharge, name), op))
        if event in ('down', 'up'):
            with pytest.raises(OSError):
                RestoreCharge._confirm_daily(op, {}, consume=True)
        else:
            RestoreCharge._confirm_daily(op, {}, consume=True)
    else:
        op.round_by_find_area = op.round_success
        op.round_by_find_and_click_area = MethodType(Operation.round_by_find_and_click_area, op)
        monkeypatch.setattr(deploy, 'daily_deploy_position', lambda *_: (1, 1))
        deploy.click_deploy(op, '通用-出战', '按钮-出战', before_input=lambda: event != 'authorization' or not events)
    fresh = ChargePlanRunRecord(1, 4)
    fresh.daily_dt, fresh.daily_left = day, 60
    if event in ('sent', 'down', 'up'):
        assert events == ['move', 'down', 'up']
        assert fresh.get(key).get('expected') and not fresh.can_plan_daily_charge(1)
    elif changed:
        assert events == ['move'] and fresh.get(key) == changed
    else:
        assert events == ([] if event == 'background' else ['move'])
        assert not fresh.get(key) and fresh.can_plan_daily_charge(1)
