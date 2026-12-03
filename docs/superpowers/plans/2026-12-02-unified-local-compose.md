# RetailQ 本机 Docker 整合实施计划

> **For agentic workers:** Use Superpowers executing-plans for the native implementation.

**Goal** 让日常启动只需一个 RetailQ Compose 项目，测试服务按需启动。

**Architecture** 主配置创建隔离的服务，附加配置将现有带标签的卷作为外部卷接入。实际切换保留原卷和短期容器回退路径。

**Tech Stack** Docker Compose、MySQL 8.4、Milvus Standalone、PowerShell。

**Spec** [本机 Docker 整合设计](../specs/2026-12-02-unified-local-compose-design.md)

- [x] 在配置回归中固定端口、profile 和独立卷。确认旧布局失败，统一主配置与卷映射通过。
- [x] 更新 README、项目内指南、仓库外完整指南及测试提示。验证默认服务和测试 profile 的实际 Compose 展开结果。
- [x] 记录应用数据标识和活动向量集合，停止要替换的容器，启动统一项目。验证数据库、向量、现有服务和一组故障测试。成功后清理旧容器和空网络，保留所有具名卷。
- [x] 记录切换与测试结果，核对远端 main 起点。交付时快进推送并以远端提交 SHA 核验。
