# HanaRelay

[English](README.md) | 简体中文

**一个助手，按需请专家。查进度，不必再叫醒一个模型。**

![HanaRelay architecture](docs/architecture.svg)

你把一份草稿交给个人助手帮忙把关，转头继续写代码，过一会儿想问问进度。查一句“审完了吗？”，为什么还要专门请一个模型来分派任务？HanaRelay 的路由和状态查询完全不调用模型：由你或现有的个人助手决定做什么，HanaRelay 负责在本地 SQLite 里记账和追踪。

## 快速开始

支持 macOS 和 Linux，需要 Python 3.11+，运行时仅依赖标准库。

```bash
git clone https://github.com/Umbrellasoldier/HanaRelay.git
cd HanaRelay
python -m hanarelay demo
python -m unittest discover -s tests -v
```

`python -m hanarelay demo` 在临时目录中完全离线运行，基于真实文本统计和 SHA-256 完成演示，不需要任何密钥或网络连接。

## 上手示例：独立审校草稿

接入具名助手（profile）是可选项，需要另行配置 Hermes Agent CLI。接入前请先阅读[运维指南](docs/operations.md)。

假设你要在发给团队前，先审一遍推广计划里的前提假设，且本机已有 `writer` 和 `critic` 两个可信助手：

```bash
python -m hanarelay init writer critic
printf '%s' 'Our rollout targets ten labs. Challenge the assumptions.' | python -m hanarelay submit draft-1 --role writer --review critic --background
python -m hanarelay status draft-1
python -m hanarelay result draft-1
```

`init` 只记录你允许调用的助手名称，不会创建助手。派发时才检查对应的配置。提交时输入会被冻结，`critic` 针对同一份冻结输入独立评审，而不是顺着 `writer` 的回复去评。传入两次 `--role` 可以并行征询两位助手。加上 `--split` 可以让他们各自回答不同的问题。

等状态变成 `ready` 再验收。如果缺少回执，先查[恢复步骤](docs/operations.md#recover-a-job)，不要重复派发。

## 如何控制调用和成本

- **没有路由模型：** 路由和状态查询均不调用模型，具体任务由你或你现有的个人助手选定。
- **避免重复派发：** 任务基于 SQLite 存储，并带有显式幂等键（如 `draft-1`）；以相同规格重放会直接返回已有记录。
- **共享并发额度：** 任务组共享容量，每个本地账本最多同时占用两个并发槽位。
- **异常处理：** 暂停会阻止新步骤启动，取消会隔离过时结果；遇到状态不明确的执行时，系统会挂起等待处理，不会擅自自动重试。
- **预估用量和人工确认：** 预算按估算值控制新任务准入；导出到本地必须经由操作者明确确认。

## 不提供什么

- **没有沙箱隔离：** 这是面向可信本地环境的 CLI，私有状态文件可能会保存提示词和回复内容。
- **不是服务商计费上限：** 暂停或取消之前已经发出的调用仍可能产生费用，预算估算也不会限制上游服务商的实际扣费。
- **不自动外发：** 不支持外部自动发布，也不会自动对外发送聊天消息。具名助手仍会把任务发给各自配置的模型服务商。
- **没有云服务或图形界面：** 仅提供本地命令行工具。

[接入个人助手](skills/hanarelay/SKILL.md) · [设计说明](docs/design.md) · [MIT 许可证](LICENSE)

本项目采用 MIT 协议开源，为独立项目，不隶属于 Hermes 或 DeepSeek。
