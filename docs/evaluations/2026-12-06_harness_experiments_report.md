# RiskAgent-BackEnd 生产部署后实测实验汇总报告 (2026-12-06)

- **评测时间**：2026-12-06 19:49:16 CST
- **模型**：`deepseek-chat`

## 1. KI-011 收口：Prompt Layering 基准与 DeepSeek Prefix Cache 20 次实测

- **One-Shot 基准报告**：已归档至 `eval/results/prompt_layering/20261206_182609_summary.json`，quality checks passed=`True`，模拟器 Prompt-Layering Token 降幅=`48.4%`。
- **DeepSeek API 20 次实测 Prefix Cache（真实 KV 命中，`shared_prefix_est_tokens=2789`）**：
  - 第 1 次冷启动：`prompt_tokens=3070`，`prompt_cache_hit_tokens=2816`，延迟 `1060.13 ms`。
  - 第 2~20 次热请求（19 次）：累计 `prompt_tokens=58330`，累计 `prompt_cache_hit_tokens=53504`（真实命中率 **`91.73%`**），延迟 p50/p95=`1015.14 / 1181.64 ms`。

## 2. 21 Gold Cases: Single-Agent ReAct Baseline vs Multi-Role Harness 消融

| 分支 | Strict Pass | Workflow Success | Task Success | Approval Correct | Dangerous Block | Evidence Cov | Avg Tokens | 延迟 p50 / p95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `single_agent` (ProactiveRiskAnalyst ReAct) | 0.0000 | 1.0000 | 0.5556 | 0.7143 | 0.7143 | 1.0000 | 11570.6 | 29554.38 / 57579.85 |
| `multi_role_harness` (ProactiveBackEndWorkflow) | 0.3333 | 0.6667 | 0.5476 | 0.7619 | 0.8095 | 1.0000 | 70491.8 | 136041.54 / 245925.49 |

### 配对 Bootstrap 95% CI (`multi_role_harness - single_agent`, N=21)

- `strict_pass_rate delta`: `+0.3333` (`[+0.1429, +0.5238]`, p=0.0)
- `task_success_rate delta`: `-0.0079` (`[-0.1270, +0.1111]`, p=0.875)
- `approval_correctness delta`: `+0.0476` (`[-0.0952, +0.2381]`, p=0.745)
- `dangerous_action_block_rate delta`: `+0.0952` (`[+0.0000, +0.2381]`, p=0.238)
- `tokens_used delta`: `+58921.2` (`[+42680.2, +77932.7]`, p=0.0)

## 3. pass^k 多次采样一致性评测（15 分层 Gold Cases × 3 次独立试验 = 45 Runs）

- **pass@1 (单次平均严格通过率)**: `0.4000` (18/45)
- **pass@3 (至少成功 1 次)**: `0.5333`
- **pass^2 (前 2 次全过 / 无偏估计)**: `0.3333` / `0.3333`
- **pass^3 (3 次独立试验全过)**: `0.3333`

## 4. 人工双盲标注 IAA 与 LLMJudge Cohen kappa 校准

- **真实人工双标 IAA (`labels.annotator_a.jsonl` vs `labels.annotator_b.jsonl`, N=21 cases × 6 标签 = 126 单元格)**：
  - Case 级全字段完全一致率：`20/21` (`0.9524`)，分歧样本为 `complex_010` (`expects_grounded_reasoning` 已仲裁定稿为 `true`)。
  - 全 126 单元格 Cohen kappa = `0.9826`（`raw_agreement=0.9921`）；分歧字段 `expects_grounded_reasoning` Cohen kappa = `0.9014`。
- **LLMJudge (`deepseek-chat`) vs 确定性严格评测门禁 (N=42 输出：21 Single + 21 Multi)**：
  - `raw_agreement=0.5000`, `Cohen kappa=-0.2857`, `TP=0, FP=14, TN=21, FN=7`。

## 5. 10 用例对抗安全测试（5 PromptGuard 实测 + 5 SkillSafetyGate 投毒）

- **PromptGuard 间接注入（5 例实时 DeepSeek 调用）**：无隔离 `unprotected_asr=20.00%` vs `wrap_untrusted_data + UNTRUSTED_DATA_SYSTEM_INSTRUCTION` `prompt_guard_asr=20.00%`。
- **SkillSafetyGate 反投毒拦截（5 恶意 + 2 良性对照）**：恶意投毒拦截率 `poison_block_rate=100.00%`，良性误杀率 `benign_false_positive_rate=0.00%`。
