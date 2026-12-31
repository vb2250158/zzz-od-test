"""只模拟窗口、进程和识别结果，不连接游戏、修改 HDR 或发送系统输入。"""
import os
import subprocess
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from one_dragon.base.config.one_dragon_config import InstanceRun
from one_dragon.base.controller import pc_controller_base, pc_game_window
from one_dragon.base.operation.application.application_run_context import (
    RunFinishReason,
)
from one_dragon.base.operation.one_dragon_finalizer import (
    AfterDoneRequest,
    execute_after_done,
)
from one_dragon.utils.log_utils import log
from zzz_od.application.one_dragon_app.zzz_one_dragon_app import ZOneDragonApp
from zzz_od.application.zzz_application_launcher import ZApplicationLauncher
from zzz_od.backend.backend_context import ZzzBackendContext
from zzz_od.context.zzz_context import ZContext
from zzz_od.controller import zzz_pc_controller
from zzz_od.operation.enter_game import open_game


@pytest.fixture
def client(tmp_path, monkeypatch):
    for key in tuple(os.environ):
        if key.startswith('OK_MANAGER_CLIENT_') or key in ('OK_MANAGER_SCRIPT_ID', 'YEYU_GAMER_ZZZ_ATTACH_PID'):
            monkeypatch.delenv(key)

    image = tmp_path / 'ZenlessZoneZero.exe'
    image.touch()
    window = SimpleNamespace(_hWnd=12, title='绝区零', close=Mock())
    windows = [window]
    process = SimpleNamespace(pid=34, created=56)
    gui = SimpleNamespace(getWindowsWithTitle=lambda _: windows)
    for module in (pc_game_window, pc_controller_base, zzz_pc_controller):
        monkeypatch.setattr(module, 'pyautogui', gui, raising=False)
    monkeypatch.setattr(pc_game_window, 'ctypes', Mock())
    monkeypatch.setattr(zzz_pc_controller, 'win32gui', SimpleNamespace(
        IsWindowVisible=lambda _: True, GetWindowText=lambda _: window.title,
    ), raising=False)
    monkeypatch.setattr(zzz_pc_controller, 'win32ts', SimpleNamespace(ProcessIdToSessionId=lambda _: 1), raising=False)
    monkeypatch.setattr(zzz_pc_controller, 'win32process', SimpleNamespace(
        GetWindowThreadProcessId=lambda _: (1, process.pid),
    ), raising=False)
    monkeypatch.setattr(pc_controller_base, 'KeyboardMouseController', Mock())
    monkeypatch.setattr(pc_controller_base, 'PcScreenshotController', Mock())
    monkeypatch.setattr(pc_game_window.PcGameWindow, 'active', Mock(return_value=True))
    controller = zzz_pc_controller.ZPcController(Mock(background_mode=False), 'mock')
    controller.set_window_title(window.title)
    monkeypatch.setattr(controller.game_win, '_process_info', lambda _: (image, process.created), raising=False)
    account = SimpleNamespace(game_path=str(image), game_region='cn')
    controller.game_win.account = account
    ctx = object.__new__(ZContext)
    ctx.controller, ctx.game_account_config, ctx.game_config = controller, account, SimpleNamespace(launch_argument=False)
    ctx.current_instance_idx = 1
    ctx.ready_for_application = True
    ctx.run_context = Mock(is_context_stop=True)
    ctx.ocr = Mock()
    return SimpleNamespace(ctx=ctx, window=window, windows=windows, process=process, image=image)


def _managed(client: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('OK_MANAGER_SCRIPT_ID', 'zzz-od')
    monkeypatch.setenv('OK_MANAGER_CLIENT_IMAGE', str(client.image))
    monkeypatch.setenv('OK_MANAGER_CLIENT_PID', str(client.process.pid))
    monkeypatch.setenv('OK_MANAGER_CLIENT_HWND', str(client.window._hWnd))
    monkeypatch.setenv('OK_MANAGER_CLIENT_CREATED', str(client.process.created))


@pytest.mark.parametrize('managed', [False, True])
def test_client_alias_keeps_original_window(
        client: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, managed: bool,
) -> None:
    if managed:
        _managed(client, monkeypatch)
    directory = client.image.parent / 'launcher'
    directory.mkdir()
    alias = directory / '..' / client.image.name
    assert alias != client.image and alias.samefile(client.image)
    client.ctx.game_account_config.game_path = str(alias)
    controller = client.ctx.controller
    assert controller.init_game_win()
    assert controller.game_win.get_win() is client.window
    assert controller.game_win.binding == (
        client.window._hWnd, client.process.pid, client.process.created, client.image, managed,
    )
    assert client.ctx.game_account_config.game_path == str(alias)
    client.process.pid += 1
    assert not controller.is_game_window_ready


@pytest.mark.parametrize('kind', ['missing', 'directory', 'copy', 'relative', 'handoff', 'other_pid'])
def test_client_does_not_accept_similar_paths_or_processes(
        client: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, kind: str,
) -> None:
    _managed(client, monkeypatch)
    image: Path = client.image
    configured = image
    if kind == 'missing':
        image.unlink()
    elif kind == 'directory':
        image.unlink()
        image.mkdir()
    elif kind == 'copy':
        configured = image.parent / 'other' / image.name
        configured.parent.mkdir()
        configured.write_bytes(image.read_bytes())
    elif kind == 'relative':
        monkeypatch.chdir(image.parent)
        configured = Path(image.name)
    elif kind == 'handoff':
        directory = image.parent / 'launcher'
        directory.mkdir()
        monkeypatch.setenv('OK_MANAGER_CLIENT_IMAGE', str(directory / '..' / image.name))
    elif kind == 'other_pid':
        client.process.pid += 1
    client.ctx.game_account_config.game_path = str(configured)
    assert not client.ctx.controller.init_game_win()


def test_alias_rechecked_if_target_changes_during_lookup(
        client: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = client.image.parent / 'launcher'
    directory.mkdir()
    alias = directory / '..' / client.image.name
    client.ctx.game_account_config.game_path = str(alias)
    check = Mock(return_value=False)
    monkeypatch.setattr(Path, 'samefile', check)
    assert not client.ctx.controller.init_game_win()
    check.assert_any_call(client.image)


def test_client_rechecks_file_identity_after_replacement(client: SimpleNamespace) -> None:
    controller = client.ctx.controller
    assert controller.init_game_win()
    old = client.image.rename(client.image.with_suffix('.old'))
    client.image.write_bytes(old.read_bytes())
    assert not old.samefile(client.image)
    assert not controller.is_game_window_ready
    assert controller.game_win.get_win() is None


def test_missing_client_never_launches(client, monkeypatch):
    client.windows.clear()
    launch, hdr = Mock(), Mock()
    monkeypatch.setattr(subprocess, 'Popen', launch)
    monkeypatch.setattr(open_game, 'DisableAutoHDR', hdr, raising=False)
    op = open_game.OpenGame(client.ctx)
    op._after_round_wait = Mock()
    result = op.open_game()
    launch.assert_not_called()
    hdr.assert_not_called()
    assert result.is_fail


def test_attach_requires_unambiguous_window_or_complete_handoff(client, monkeypatch):
    other = SimpleNamespace(_hWnd=99, title=client.window.title, close=Mock())
    client.windows.append(other)
    monkeypatch.setenv('YEYU_GAMER_ZZZ_ATTACH_PID', str(client.process.pid))
    c = client.ctx.controller
    assert not c.init_game_win()
    monkeypatch.setenv('OK_MANAGER_SCRIPT_ID', 'zzz-od')
    monkeypatch.setenv('OK_MANAGER_CLIENT_IMAGE', str(client.image))
    monkeypatch.setenv('OK_MANAGER_CLIENT_PID', str(client.process.pid))
    monkeypatch.setenv('OK_MANAGER_CLIENT_HWND', str(client.window._hWnd))
    assert not c.init_game_win()
    monkeypatch.setenv('OK_MANAGER_CLIENT_CREATED', str(client.process.created))
    assert c.init_game_win()
    assert c.game_win.get_win() is client.window
    ZzzBackendContext(client.ctx).close_game()
    client.window.close.assert_called_once()
    other.close.assert_not_called()
    client.process.created += 1
    assert not c.is_game_window_ready
    c.close_game()
    client.window.close.assert_called_once()


def test_validated_client_never_downgrades_to_standalone(client, monkeypatch):
    env = {
        'OK_MANAGER_SCRIPT_ID': 'zzz-od',
        'OK_MANAGER_CLIENT_IMAGE': str(client.image),
        'OK_MANAGER_CLIENT_PID': str(client.process.pid),
        'OK_MANAGER_CLIENT_HWND': str(client.window._hWnd),
        'OK_MANAGER_CLIENT_CREATED': str(client.process.created),
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    c = client.ctx.controller
    assert c.init_game_win()
    for key in env:
        monkeypatch.delenv(key)
    c.game_win.begin_run()
    assert not c.init_game_win()
    assert c.game_win.get_hwnd() is None and c.game_win.get_win() is None
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert c.init_game_win()


@pytest.mark.parametrize('action', ['handles', 'mouse', 'gamepad', 'tap', 'press'])
def test_stale_process_has_no_input_target(client, monkeypatch, action):
    c = client.ctx.controller
    assert c.init_game_win()
    c.background_mode = True
    c.gamepad_action_keys = {'menu': ['xbox_a']}
    events = Mock()
    monkeypatch.setattr(pc_controller_base, 'win32gui', events)
    monkeypatch.setattr(pc_controller_base, 'time', Mock())
    c.btn_controller = events
    client.process.created += 1
    assert not c.is_game_window_ready
    if action == 'handles':
        assert c.game_win.get_hwnd() is None and c.game_win.get_win() is None
    elif action == 'mouse':
        assert not c.click()
    elif action == 'gamepad':
        assert not c.click(gamepad_key='menu')
    elif action == 'tap':
        c.btn_tap('xbox_a')
    else:
        c.btn_press('xbox_a')
    assert not events.mock_calls
    c.btn_release('xbox_a')
    events.release.assert_called_once_with('xbox_a')


@pytest.mark.parametrize('background', [False, True])
@pytest.mark.parametrize('changed', [False, True])
def test_target_rechecked_after_move_or_activation(client, monkeypatch, background, changed):
    c = client.ctx.controller
    assert c.init_game_win()
    c.background_mode = background

    def on_move(*_):
        if changed:
            client.process.created += 1

    mouse = Mock()
    mouse.moveTo.side_effect = mouse.SendMessage.side_effect = on_move
    monkeypatch.setattr(pc_controller_base, 'win32gui', mouse)
    monkeypatch.setattr(pc_controller_base, 'pyautogui', mouse)
    monkeypatch.setattr(pc_controller_base, 'time', Mock())
    monkeypatch.setattr(pc_controller_base, 'owned_foreground_click', lambda *_: nullcontext(lambda: True))
    monkeypatch.setattr(c.game_win, 'game2win_pos', lambda p: p)
    sent = c.click(None if background else SimpleNamespace(x=8, y=9))
    assert sent is not changed
    assert mouse.PostMessage.call_count == (2 if background and not changed else 0)
    assert mouse.mouseDown.call_count == mouse.mouseUp.call_count == int(not background and not changed)


@pytest.mark.parametrize('event', ['same', 'failed', 'stopped', 'reused', 'different', 'short', 'off'])
def test_borrowed_client_close(client, monkeypatch, event):
    ctx = client.ctx
    assert ctx.controller.init_game_win()
    ctx.cli_close_game = event != 'off'
    monkeypatch.setattr(log, 'isEnabledFor', lambda _: False)
    capture = Mock(return_value=np.zeros((1080, 1920, 3), dtype=np.uint8))
    monkeypatch.setattr(ctx.controller, 'get_screenshot', capture)
    read = ctx.ocr.run_ocr_single_line
    read.return_value = 'UID:' + '1' * (8 if event == 'short' else 9)
    ctx.prepare_auto_close()
    if event == 'different':
        read.return_value = 'UID:' + '2' * 9
    if event == 'reused':
        client.process.created += 1
    reason = {'failed': RunFinishReason.FAILED, 'stopped': RunFinishReason.STOPPED}
    result = SimpleNamespace(finish_reason=reason.get(event, RunFinishReason.COMPLETED))
    ctx.run_context.last_run_result = result
    request = AfterDoneRequest(close_game=ctx.cli_close_game)
    execute_after_done(ctx, result, request)
    execute_after_done(ctx, result, request)
    assert client.window.close.call_count == int(event == 'same')
    if event == 'off':
        capture.assert_not_called()


def test_explicit_instance_never_relabels_current_account():
    ctx = Mock(current_instance_idx=1)
    config = ctx.one_dragon_config
    config.instance_list = [SimpleNamespace(idx=1), SimpleNamespace(idx=2)]
    config.current_active_instance = config.instance_list[0]
    launcher = object.__new__(ZApplicationLauncher)
    launcher.ctx = ctx
    assert not launcher.set_temp_instance_config([2])
    config.set_temp_instance_indices.assert_not_called()
    assert launcher.set_temp_instance_config([1])
    config.instance_run = InstanceRun.ALL.value.value
    config.instance_list_in_od = [config.instance_list[1]]
    app = object.__new__(ZOneDragonApp)
    app.ctx = ctx
    with pytest.raises(RuntimeError):
        app.handle_init()
    ctx.switch_instance.assert_not_called()
