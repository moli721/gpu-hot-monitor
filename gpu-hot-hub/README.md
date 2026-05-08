# GPU Hot Hub

GPU Hot Hub 是中心端服务，用于接收多台 GPU 节点上报的数据，并通过内置 Web 仪表盘集中展示节点在线状态和 GPU 运行指标。

## 功能特性

- 基于 FastAPI，结构简单，方便扩展。
- 提供 `POST /api/ingest` 接口，供节点端上报 GPU 数据。
- 提供 `GET /api/nodes` 和 `GET /api/history/{node_id}`，供仪表盘读取当前状态和历史曲线。
- 内置 Web 仪表盘，默认每 10 秒自动刷新。
- 节点超过 60 秒没有上报时会显示为离线。
- 上报和删除节点接口使用 Bearer Token 鉴权。

## 环境要求

- Python 3.8+
- FastAPI、Uvicorn、Pydantic

## 本地运行

1. 安装依赖：

```bash
pip install -r requirements.txt
```

2. 启动中心端服务：

```bash
GPU_HOT_TOKEN=your-token uvicorn center:app --host 0.0.0.0 --port 8080
```

3. 打开仪表盘：

```text
http://127.0.0.1:8080
```

API 文档地址：

```text
http://127.0.0.1:8080/docs
```

## API 简介

节点端上报数据：

```http
POST /api/ingest
Authorization: Bearer your-token
Content-Type: application/json
```

查看节点列表：

```http
GET /api/nodes
```

查看单个节点历史：

```http
GET /api/history/{node_id}
```

## systemd 示例

可以参考 `gpu-hot-center.service`，把中心端服务配置为 Linux 后台常驻服务。部署到生产环境时，请修改其中的工作目录、运行用户和 `GPU_HOT_TOKEN`。
