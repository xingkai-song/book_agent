# 书伴

面向多人使用的 EPUB 阅读器。读者手动标记已读位置，伴读问答从已读原文中寻找依据，可点击引用跳回正文。支持邀请注册、跨设备续读和 BYOK。读者可自行配置 Base URL、模型 ID 和 API Key，即使平台模型目录为空也能提问。

## 本机启动

安装 Docker Compose、Python 3 和 Node.js，启动 Docker。在项目根目录执行以下命令。

```bash
./start
```

打开 [本机书架](http://127.0.0.1:8765)。更新代码后再执行同一条命令。运行 `./start invite` 生成注册邀请码，`./start stop` 停止服务并保留数据。使用问答功能还需要[准备本地模型并配置回答服务](docs/deployment.md#本机一键启动)。

## 项目文档

- [部署指南](docs/deployment.md) 包含 Docker Compose、管理员初始化、邀请注册、单机书架迁移和恢复演练。
- [系统架构](docs/architecture.md) 说明进程边界、任务状态、HTTP 接口和源码入口。
- [验收记录](.scratch/multi-user/verification.md) 区分自动化测试、真实 BGE 推理、模拟回答服务和仍需在部署环境验证的事项。
- [术语表](GLOSSARY.md) 定义浏览位置、已读范围、问答证据和伴读会话。

服务使用 Python、Django、PostgreSQL、React 和独立的 BGE 推理进程。新环境从空书架开始。原书、模型权重、部署凭据和证书不随仓库分发。
