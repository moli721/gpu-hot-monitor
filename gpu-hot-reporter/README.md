# gpu-hot reporter

这个目录里的 `reporter.py` 用来把当前 GPU 服务器的 gpu-hot 数据主动上报到中心节点。

默认配置：

```bash
GPU_HOT_URL=http://127.0.0.1:1312/api/gpu-data
GPU_HOT_CENTER_URL=http://<center-host>:18081/api/ingest
GPU_HOT_INGEST_TOKEN=中心节点生成的共享reporter token
GPU_HOT_REPORT_INTERVAL=60
```


## 手动测试

```bash
cd /data1/xiaohan/gpu-hot-reporter
python3 reporter.py --once
```

如果成功，中心服务页面应该能看到这个节点：

```text
http://<center-host>:18081
```

## 常驻运行

前台运行：

```bash
cd /data1/xiaohan/gpu-hot-reporter
python3 reporter.py
```

后台临时运行：

```bash
cd /data1/xiaohan/gpu-hot-reporter
nohup python3 reporter.py > reporter.log 2>&1 &
```

查看日志：

```bash
tail -f /data1/xiaohan/gpu-hot-reporter/reporter.log
```

## systemd 示例

把 `gpu-hot-reporter.service` 复制到 `/etc/systemd/system/` 后启用：

```bash
sudo cp /data1/xiaohan/gpu-hot-reporter/gpu-hot-reporter.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now gpu-hot-reporter
sudo systemctl status gpu-hot-reporter
```

查看 systemd 日志：

```bash
journalctl -u gpu-hot-reporter -f
```

如果中心服务换了地址或 token，改 `gpu-hot-reporter.service` 里的环境变量即可。

`GPU_HOT_CENTER_URL` 可以填中心站点根地址，例如：

```bash
GPU_HOT_CENTER_URL=http://<center-host>:18081
```

脚本会自动补成 `/api/ingest`。如果你已经填了完整接口地址也可以：

```bash
GPU_HOT_CENTER_URL=http://<center-host>:18081/api/ingest
```
