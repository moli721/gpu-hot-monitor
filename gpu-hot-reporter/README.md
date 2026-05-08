# gpu-hot reporter

这个目录里的 `reporter.py` 用来把当前 GPU 服务器的 gpu-hot 数据主动上报到中心节点。

主要配置都在本地 `reporter.ini` 里。公开仓库只提供 `reporter.ini.example` 示例配置，真实 `reporter.ini` 不建议提交到 Git。

首次使用时可以复制一份示例配置：

```bash
cp reporter.ini.example reporter.ini
```

以后中心节点 IP/端口、本机 gpu-hot 端口、节点名、token、上报间隔都优先改 `reporter.ini`：

```ini
[reporter]
node_id = gpu-node-01
interval_seconds = 10
timeout_seconds = 5

[local_gpu_hot]
scheme = http
host = 127.0.0.1
port = 1314
path = /api/gpu-data

[center]
scheme = http
host = your-center-host
port = 8080
path = /api/ingest
token = change-me
```

如果本机 gpu-hot Docker 端口映射是 `1314 -> 1312`，则 `[local_gpu_hot] port = 1314`。

如果中心服务换到新机器或新端口，只改：

```ini
[center]
host = 新中心节点IP
port = 新中心服务端口
```

如果本机 gpu-hot 换了端口，只改：

```ini
[local_gpu_hot]
port = 新的本机端口
```

注意：SSH 登录端口和中心服务 HTTP 端口不是一回事，reporter 上报只使用 `[center]` 中配置的 HTTP 地址。

## 手动测试

```bash
cd gpu-hot-reporter
python3 reporter.py --once
```

如果成功，中心服务页面应该能看到这个节点：

```text
http://中心服务地址:8080
```

## 常驻运行

前台运行：

```bash
cd gpu-hot-reporter
python3 reporter.py
```

后台临时运行：

```bash
nohup python3 reporter.py > reporter.log 2>&1 &
```

查看日志：

```bash
tail -f reporter.log
```

## systemd 示例

先根据实际部署路径修改 `gpu-hot-reporter.service` 里的 `WorkingDirectory`、`GPU_HOT_CONFIG` 和 `ExecStart`，再复制到 `/etc/systemd/system/` 后启用：

```bash
sudo cp gpu-hot-reporter.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now gpu-hot-reporter
sudo systemctl status gpu-hot-reporter
```

查看 systemd 日志：

```bash
journalctl -u gpu-hot-reporter -f
```

如果改了 `reporter.ini`，重启服务生效：

```bash
sudo systemctl restart gpu-hot-reporter
```

如果改了 `gpu-hot-reporter.service`，需要重新复制并 reload：

```bash
sudo cp gpu-hot-reporter.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl restart gpu-hot-reporter
```

## 覆盖配置

一般只改 `reporter.ini` 就够了。如果临时测试，也可以用命令行覆盖：

```bash
python3 reporter.py --once --center-url http://中心服务地址:8080/api/ingest
python3 reporter.py --once --gpu-hot-url http://127.0.0.1:1314/api/gpu-data
```
