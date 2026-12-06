# CI/CD Pipeline

## 概述

本项目使用单文件 GitHub Actions workflow（`.github/workflows/ci.yml`），包含 2 个 Job 组成的流水线：

```
test (Unit Tests) → build-and-push (Build & Push Image (ghcr.io) + 可选 kind 部署)
```

## 触发条件

| 事件 | 执行的 Job | 说明 |
|------|-----------|------|
| Pull Request → main | `test` | 运行完整单元测试套件（含 Redis service） |
| Push → main | `test` → `build-and-push` | 单元测试全绿后构建并推送 `linux/amd64` 镜像到 `ghcr.io` |

## Job 说明

### 1. test — 单元测试

- **运行环境**：`ubuntu-latest` + Python 3.13
- **依赖服务**：`redis:7-alpine`（`6379:6379`，带 `redis-cli ping` 健康检查）
- **环境变量**：`REDIS_URL=redis://localhost:6379/0`、`LLM_API_KEY=ci-dummy-key`、`LLM_BASE_URL=https://api.deepseek.com`、`MYSQL_PASSWORD=""`
- **命令**：`PYTHONPATH=src python -m pytest tests/unit/ -v --tb=short`（无 `continue-on-error`，失败即阻断下游构建）
- **pytest 配置（`pytest.ini`）**：已设置 `asyncio_default_fixture_loop_scope = function` 与 Starlette `httpx` deprecation warning 过滤（commit `1ef8291` / `15e9ccf`）

### 2. build-and-push — 构建与推送 GHCR（及可选 kind 部署）

- **触发条件**：`needs: test`，且仅在 `github.ref == 'refs/heads/main' && github.event_name == 'push'` 时执行
- **权限**：`contents: read`、`packages: write`（使用 `GITHUB_TOKEN` 登录 `ghcr.io`）
- **镜像地址与 Tag**：`ghcr.io/zheng-chuan/riskagent-backend:sha-<12位 commit SHA>` 与 `:latest`（`platforms: linux/amd64`，启用 GitHub Actions cache `type=gha`）
- **可选 kind 部署**：仅当 Repository Variable `DEPLOY_TARGET == 'kind'` 时执行：
  1. 使用 `helm/kind-action@v1` 创建临时 kind 集群
  2. 本地构建镜像并 `kind load docker-image`
  3. 使用 `deploy/k8s/values-ci.yaml` + `--set image.tag` + `--set image.pullPolicy=Never` 部署
  4. `kubectl wait` 等待 `mcp-server` Pod 就绪（带 `continue-on-error: true`）并输出 Pod 状态

## 生产 k3s 镜像交付实况（`volc-ecs`）

- CI 每次 push `main` 均会将 `linux/amd64` 镜像推送到 `ghcr.io/zheng-chuan/riskagent-backend`。
- 在 `volc-ecs`（`risk-agent` namespace）实测时，ECS 节点直接拉取 `ghcr.io` 受 CDN 限速约 **17.9 KB/s**（且 `ghcr.m.daocloud.io` 镜像代理返回 **403**），因此当前生产 k3s 部署采用在 ECS 本机构建同款 `linux/amd64` `Dockerfile` 并导入 `k3s containerd` 的方式（配合 `deploy/k8s/values-k3s.yaml` 的 `image.pullPolicy: IfNotPresent`）。

## 扩展点

通过 GitHub Repository Variables 配置（Settings → Secrets and variables → Actions → Variables）：

| Variable | 默认值 | 说明 |
|----------|--------|------|
| `DEPLOY_TARGET` | 未设置 | 未设置时仅构建推送 `ghcr.io`；设为 `kind` 时额外触发 CI 临时集群冒烟部署 |

## 本地复现

### 运行单元测试

```bash
PYTHONPATH=src .venv/bin/python -m pytest tests/unit/ -v --tb=short
```

### 构建 Docker 镜像

```bash
make docker-build IMAGE_TAG=sha-xxxxxx
```

### 部署到 kind（CI 模式）

```bash
# 前提：已安装 kind 并创建集群
kind create cluster --name ci-test

# 构建镜像
make docker-build IMAGE_TAG=sha-xxxxxx

# 加载到 kind
kind load docker-image riskagent/backend:sha-xxxxxx --name ci-test

# Helm 部署
helm upgrade --install riskagent deploy/k8s/ \
  -f deploy/k8s/values-ci.yaml \
  --set image.tag=sha-xxxxxx \
  --set image.pullPolicy=Never \
  --create-namespace -n riskagent
```

## CI values 说明

`deploy/k8s/values-ci.yaml` 针对 GitHub Actions runner（7GB RAM）进行了降配：

| 组件 | CPU Request/Limit | Memory Request/Limit | 持久化 |
|------|-------------------|----------------------|--------|
| mcp | 250m / 1 | 384Mi / 1Gi | — |
| mysql | 250m / 1 | 512Mi / 2Gi | 2Gi |
| redis | 50m / 250m | 128Mi / 256Mi | 1Gi |
| chroma | 100m / 500m | 256Mi / 512Mi | 1Gi |

Prometheus 和 Grafana 在 CI 中禁用，减少资源消耗。
