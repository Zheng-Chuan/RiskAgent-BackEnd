"""生产入口必须遵守 DISABLE_PROACTIVE_MONITORS.

该开关原先只在 ProactiveWorkflow.start_agents() 中读取, 生产入口
main.py -> server.start_proactive_monitors() 并不检查, 因此 k3s 里设置了
DISABLE_PROACTIVE_MONITORS=true 仍会启动 5 个常驻巡检 Agent 并持续调用 LLM.
"""

from __future__ import annotations

import asyncio
import sys
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import main as entry  # noqa: E402
from riskagent_backend import server  # noqa: E402

MONITOR_CLASSES = (
    "ProactiveIntentAgent",
    "ProactiveOrchestratorAgent",
    "ProactiveCriticAgent",
    "ProactiveSystemEngineerAgent",
    "ProactiveRiskAnalystAgent",
)


@pytest.fixture(autouse=True)
def _clean_monitor_registry():
    server._proactive_agents = []
    yield
    server._proactive_agents = []


def test_start_proactive_monitors_skips_all_agents_when_disabled(monkeypatch):
    monkeypatch.setenv("DISABLE_PROACTIVE_MONITORS", "true")
    with ExitStack() as stack:
        mocks = {name: stack.enter_context(patch.object(server, name)) for name in MONITOR_CLASSES}
        asyncio.run(server.start_proactive_monitors())
    assert server.get_proactive_monitors() == []
    for name in MONITOR_CLASSES:
        mocks[name].assert_not_called()


def test_start_proactive_monitors_starts_five_agents_when_enabled(monkeypatch):
    monkeypatch.delenv("DISABLE_PROACTIVE_MONITORS", raising=False)
    with ExitStack() as stack:
        mocks = {}
        for name in MONITOR_CLASSES:
            cls_mock = stack.enter_context(patch.object(server, name))
            cls_mock.return_value.start_background_monitor = AsyncMock()
            mocks[name] = cls_mock
        asyncio.run(server.start_proactive_monitors())
    assert len(server.get_proactive_monitors()) == 5
    for cls_mock in mocks.values():
        cls_mock.assert_called_once_with()


def test_main_does_not_start_monitor_thread_when_disabled(monkeypatch):
    monkeypatch.setenv("DISABLE_PROACTIVE_MONITORS", "true")
    monkeypatch.setenv("MCP_TRANSPORT", "stdio")
    with patch.object(entry.threading, "Thread") as thread_cls, patch.object(entry.mcp, "run") as mcp_run:
        entry.main()
    thread_cls.assert_not_called()
    mcp_run.assert_called_once()


def test_main_starts_monitor_thread_when_enabled(monkeypatch):
    monkeypatch.delenv("DISABLE_PROACTIVE_MONITORS", raising=False)
    monkeypatch.setenv("MCP_TRANSPORT", "stdio")
    with patch.object(entry.threading, "Thread") as thread_cls, patch.object(entry.mcp, "run") as mcp_run:
        entry.main()
    thread_cls.assert_called_once()
    assert thread_cls.call_args.kwargs["name"] == "proactive-monitor"
    thread_cls.return_value.start.assert_called_once()
    mcp_run.assert_called_once()
