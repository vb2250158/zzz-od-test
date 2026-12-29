"""咖啡店、录像店和邮件的应用运行记录与界面事件。"""
from unittest.mock import MagicMock, call

import pytest

from one_dragon.base.operation.application_base import ApplicationEventId
from one_dragon.base.operation.application_run_record import AppRunRecord
from zzz_od.application.coffee.coffee_app import CoffeeApp
from zzz_od.application.email_app.email_app import EmailApp
from zzz_od.application.random_play.random_play_app import RandomPlayApp
from zzz_od.application.zzz_application import ZApplication


@pytest.mark.parametrize('app_cls', [CoffeeApp, RandomPlayApp, EmailApp])
def test_daily_app_stopped_before_first_round(app_cls: type[ZApplication]) -> None:
    """开始后立即停止，仍需先刷新运行记录并配对发出应用事件。"""
    ctx = MagicMock()
    ctx.run_context.is_app_need_notify.return_value = False
    ctx.run_context.is_context_stop = True
    app = app_cls(ctx)
    record = ctx.run_context.get_run_record.return_value

    result = app.execute()

    assert not result.success
    assert record.method_calls == [
        call.check_and_update_status(),
        call.update_status(AppRunRecord.STATUS_RUNNING),
        call.update_status(AppRunRecord.STATUS_FAIL),
    ]
    assert ctx.dispatch_event.call_args_list == [
        call(ApplicationEventId.APPLICATION_START.value, app.app_id),
        call(ApplicationEventId.APPLICATION_STOP.value, app.app_id),
    ]
