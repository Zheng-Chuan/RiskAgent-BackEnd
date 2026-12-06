"""自主处置链路 - 简单处置 + 人类升级 + 结果追踪与 Skill 沉淀 (16.4.1 + 16.4.2 + 16.4.3)."""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from riskagent_backend.orchestration.tool_executor import (
    execute_agent_command,
    new_agent_command,
)
from riskagent_backend.perception.signals import PerceptionSignal, SignalSeverity
from riskagent_backend.perception.escalation import SystemEvent
from riskagent_backend.skills.skill_contract import validate_skill
from riskagent_backend.skills.skill_safety import validate_skill_safety
from riskagent_backend.utils.background_tasks import spawn_background_task
from riskagent_backend.utils.ids import new_command_id, new_run_id

logger = logging.getLogger(__name__)


class RemediationAction(str, Enum):
    """处置动作类型."""
    LOG_ALERT = "log_alert"           # P6: 记录告警
    LOG_NOTIFICATION = "log_notification"  # P6: 记录通知
    RESTART_SUGGESTION = "restart_suggestion"  # P6: 重启建议
    ASK_HUMAN = "ask_human"           # P7: 人类升级
    NO_ACTION = "no_action"           # 无需处置


class RemediationResult:
    """处置结果记录 (P9: 追踪与沉淀)."""

    def __init__(
        self,
        *,
        result_id: str | None = None,
        action: RemediationAction = RemediationAction.NO_ACTION,
        event_id: str = "",
        success: bool = True,
        description: str = "",
        skill_created: bool = False,
        timestamp: datetime | None = None,
        receipt: dict[str, Any] | None = None,
        action_mode: str = "governed_advisory",
    ) -> None:
        self.result_id = result_id or str(uuid.uuid4())
        self.action = action
        self.event_id = event_id
        self.success = success
        self.description = description
        self.skill_created = skill_created
        self.timestamp = timestamp or datetime.now(timezone.utc)
        self.receipt = receipt
        self.action_mode = action_mode

    def to_dict(self) -> dict[str, Any]:
        return {
            "result_id": self.result_id,
            "action": self.action.value,
            "event_id": self.event_id,
            "success": self.success,
            "description": self.description,
            "skill_created": self.skill_created,
            "timestamp": self.timestamp.isoformat(),
            "action_mode": self.action_mode,
            "receipt": dict(self.receipt) if isinstance(self.receipt, dict) else None,
        }


class RemediationManager:
    """
    自主处置管理器.

    P6 (16.4.1): 简单自主处置 - 低风险操作经 tool_executor 治理执行 (governed_advisory + receipt)
    P7 (16.4.2): 复杂问题人类升级 - 通过 ask_human 节点升级
    P9 (16.4.3): 处置结果追踪与 Skill 沉淀（经反投毒校验后可选写入 SkillStore / PersistenceBackend）
    """

    def __init__(
        self,
        *,
        skill_store: Any | None = None,
        persistence: Any | None = None,
    ) -> None:
        self._results: list[RemediationResult] = []
        self._total_actions = 0
        self._total_successful = 0
        self._total_human_escalations = 0
        self._total_skills_created = 0
        self._skill_patterns: dict[str, dict[str, Any]] = {}
        self._skill_store = skill_store
        self._persistence = persistence

    def remediate(self, event: SystemEvent) -> RemediationResult:
        """
        根据事件严重级别选择处置动作.

        - critical: 先尝试低风险自主处置，然后升级人类
        - warning: 低风险自主处置 (记录告警/通知)
        """
        self._total_actions += 1

        if event.severity == "critical":
            # P6: 先执行低风险自主处置
            result = self._execute_low_risk_action(event)
            # P7: 同时生成人类升级请求
            self._total_human_escalations += 1
            logger.info(
                f"Critical event {event.event_id} escalated to human. "
                f"Auto-action: {result.action.value}"
            )
            result.description = f"{result.description}; escalated to human for review"
            return result

        elif event.severity == "warning":
            # P6: 低风险自主处置
            result = self._execute_low_risk_action(event)
            return result

        else:
            result = RemediationResult(
                action=RemediationAction.NO_ACTION,
                event_id=event.event_id,
                description="No action needed",
                action_mode="governed_advisory",
            )
            self._results.append(result)
            return result

    def _execute_low_risk_action(self, event: SystemEvent) -> RemediationResult:
        """执行低风险自主处置 (P6: 16.4.1), 经 tool_executor 治理并生成真实 receipt."""
        signals = event.signals
        primary_signal = signals[0] if signals else None

        if primary_signal and primary_signal.source == "docker":
            if primary_signal.metric == "container_status" and primary_signal.value in ("exited", "dead"):
                action = RemediationAction.RESTART_SUGGESTION
                desc = f"Container {primary_signal.context.get('container_name', 'unknown')} exited. Suggesting restart."
            else:
                action = RemediationAction.LOG_ALERT
                desc = f"Docker alert: {primary_signal.metric}={primary_signal.value}"
        elif primary_signal and primary_signal.source == "redis":
            action = RemediationAction.LOG_ALERT
            desc = f"Redis alert: {primary_signal.metric}={primary_signal.value}"
        elif primary_signal and primary_signal.source == "mysql":
            action = RemediationAction.LOG_NOTIFICATION
            desc = f"MySQL alert: {primary_signal.metric}={primary_signal.value}"
        else:
            action = RemediationAction.LOG_ALERT
            desc = event.description

        # KI-003: 路由到 tool_executor 生成真实治理 receipt (governed_advisory, 禁止无条件 success=True)
        run_id = str(event.event_id or "").strip() or new_run_id("remediation")
        cmd = new_agent_command(
            run_id=run_id,
            command_id=new_command_id(),
            target_agent="system_engineer",
            action="collect_metrics",
            params={
                "event_id": event.event_id,
                "remediation_action": action.value,
                "action_mode": "governed_advisory",
            },
            timeout_ms=2000,
            expected_output_schema="tool_result.v1",
        )
        receipt = execute_agent_command(cmd)
        if isinstance(receipt, dict):
            evidence = dict(receipt.get("evidence") or {})
            evidence["action_mode"] = "governed_advisory"
            evidence["remediation_action"] = action.value
            receipt["evidence"] = evidence
            receipt["action_mode"] = "governed_advisory"
        success = bool(isinstance(receipt, dict) and receipt.get("ok"))

        result = RemediationResult(
            action=action,
            event_id=event.event_id,
            success=success,
            description=desc,
            receipt=receipt if isinstance(receipt, dict) else None,
            action_mode="governed_advisory",
        )

        logger.info(
            "Remediation action (%s): %s - %s (ok=%s)",
            result.action_mode,
            action.value,
            desc,
            success,
        )

        self._results.append(result)
        if success:
            self._total_successful += 1
            # P9: 沉淀经验（仅在真实成功且通过反投毒校验后）
            self._try_create_skill(event, result)

        return result

    def _dispatch_async(self, coro: Any, *, name: str) -> None:
        """在同步或异步上下文中安全调度持久化协程."""
        try:
            asyncio.get_running_loop()
            spawn_background_task(coro, name=name)
        except RuntimeError:
            try:
                asyncio.run(coro)
            except Exception as exc:  # noqa: BLE001 - 持久化失败不阻断同步处置
                logger.warning("Async remediation skill persistence failed (%s): %s", name, exc)

    def _try_create_skill(self, event: SystemEvent, result: RemediationResult) -> None:
        """P9 (16.4.3): 从成功的处置中提取 Skill 模式, 经反投毒校验后可选落盘."""
        if not result.success:
            return

        primary = event.signals[0] if event.signals else None
        if not primary:
            return

        pattern_key = f"{primary.source}_{primary.metric}_{primary.value}"
        clean_name = re.sub(r"[^\w\u4e00-\u9fff\-]", "_", f"remediation_{pattern_key}")[:50].strip("_")
        if not clean_name:
            clean_name = "remediation_skill"

        skill_candidate = {
            "name": clean_name,
            "summary": f"{primary.source} {primary.metric}={primary.value} -> {result.action.value}"[:80],
            "tags": ["remediation", str(primary.source)],
            "applicable_conditions": [f"{primary.source}.{primary.metric} == {primary.value}"],
            "steps": [
                {
                    "description": f"Execute governed advisory action {result.action.value}: {result.description}",
                    "expected_outcome": result.action.value,
                }
            ],
            "failure_boundary": "governed_advisory_only; escalate critical events to human",
            "confidence": 0.85,
            "write_origin": "auto",
            "status": "active",
            "source_run_id": event.event_id or result.result_id,
            "source_agent_id": "remediation_manager",
        }
        receipts = [result.receipt] if isinstance(result.receipt, dict) else None
        safe, reasons = validate_skill_safety(skill_candidate, receipts=receipts)
        if not safe:
            logger.warning(
                "Remediation skill rejected by anti-poisoning gate key=%s reasons=%s",
                pattern_key,
                reasons,
            )
            return

        validated_skill = validate_skill(skill_candidate)

        if pattern_key not in self._skill_patterns:
            self._skill_patterns[pattern_key] = {
                "source": primary.source,
                "metric": primary.metric,
                "value": primary.value,
                "action": result.action.value,
                "first_seen": result.timestamp.isoformat(),
                "occurrence_count": 0,
                "skill_id": validated_skill["skill_id"],
            }
            self._total_skills_created += 1
            logger.info("New skill pattern created: %s -> %s", pattern_key, result.action.value)

        self._skill_patterns[pattern_key]["occurrence_count"] += 1
        result.skill_created = True

        if self._skill_store is not None:
            self._dispatch_async(
                self._skill_store.create(validated_skill),
                name=f"remediation_skill_store:{validated_skill['skill_id']}",
            )
        elif self._persistence is not None:
            self._dispatch_async(
                self._persistence.persist_skill(validated_skill),
                name=f"remediation_persist_skill:{validated_skill['skill_id']}",
            )

    def get_results(self) -> list[RemediationResult]:
        """获取处置结果列表."""
        return list(self._results)

    def get_skill_patterns(self) -> dict[str, dict[str, Any]]:
        """获取沉淀的 Skill 模式."""
        return dict(self._skill_patterns)

    def get_stats(self) -> dict[str, Any]:
        """获取处置统计."""
        return {
            "total_actions": self._total_actions,
            "total_successful": self._total_successful,
            "total_human_escalations": self._total_human_escalations,
            "total_skills_created": self._total_skills_created,
            "skill_patterns_count": len(self._skill_patterns),
            "results_count": len(self._results),
        }
