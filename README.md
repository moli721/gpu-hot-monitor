# GPU Hot Monitor

GPU Hot Monitor 是一套轻量级 GPU 监控与上报工具，用于把多台 GPU 服务器的运行状态集中展示到一个 Web 仪表盘中。

仓库包含两个子项目：

- `gpu-hot-hub`：中心端服务，负责接收节点上报、维护在线状态，并提供 Web 仪表盘。
- `gpu-hot-reporter`：节点端上报脚本，负责读取本机 gpu-hot 数据并定时推送到中心端。

## 功能特性

- 中心端基于 FastAPI，提供简单的 REST API。
- 节点端支持配置文件、环境变量和命令行参数覆盖。
- Web 仪表盘自动刷新，展示节点在线状态、GPU 利用率、显存、温度和功耗。
- 支持 Bearer Token 保护上报和删除节点接口。
- 提供 systemd 示例，方便在 Linux 服务器上常驻运行。

## 目录结构

```text
.
├── gpu-hot-hub/          # 中心端服务和仪表盘
└── gpu-hot-reporter/     # 节点端上报脚本
```

## 快速开始

先启动中心端：

```bash
cd gpu-hot-hub
pip install -r requirements.txt
GPU_HOT_TOKEN=your-token uvicorn center:app --host 0.0.0.0 --port 8080
```

然后在 GPU 节点上配置并启动上报端：

```bash
cd gpu-hot-reporter
cp reporter.ini.example reporter.ini
python3 reporter.py --once
```

如果单次上报成功，可以改为常驻运行：

```bash
python3 reporter.py
```

更多部署说明见各子项目 README：

- `gpu-hot-hub/README.md`
- `gpu-hot-reporter/README.md`

## 安全提醒

公开仓库中不要提交真实的 `reporter.ini`、访问 token、服务器 IP、SSH 用户名或日志文件。仓库里的 `.gitignore` 已默认忽略本地配置、日志、虚拟环境和 Python 缓存。

