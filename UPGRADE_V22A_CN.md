# Collector V2.2A（OCR Beta）升级指南

本版本保留 V2.1.1 的恢复逻辑，增加本地图片截图和 OCR，使用独立 Image_OCR 工作表。不删除历史数据，不更改数据库身份。请仅处理有权采集的群聊。

## 前提

先完成原有 [安装指南](Setup_Guide_CN.pdf) 的部署，并确认 V2.1 或 V2.1.1 运行正常。将本仓库新增的六个 Python 文件复制至现有采集目录，不覆盖私人配置。保留旧程序。

```bash
cd ~/wechat-collector
sudo apt install -y tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng
tesseract --list-langs
python3 -m unittest -v test_v22a
```

## 升级

关闭浏览器以避免干扰 UI 操作。停止现有服务并备份：

```bash
sudo systemctl stop wechat-collector.service wechat-google-sync.timer wechat-google-sync.service
sqlite3 data/wechat_live.db ".backup data/wechat_before_v22a.db"
sudo cp /etc/systemd/system/wechat-collector.service /etc/systemd/system/wechat-collector.service.pre-v22a
sudo cp /etc/systemd/system/wechat-google-sync.service /etc/systemd/system/wechat-google-sync.service.pre-v22a
```

编辑 collector 服务的 ExecStart：将原 Python 文件名替换为 wechat_collector_v22a.py，增加 --ocr，保留原有 --db、--group 和其他参数。Google 同步服务中将 google_sync.py 替换为 google_sync_v22a.py，保留虚拟环境、参数和环境变量。每个群必须使用显式 --group 参数。

将新版 wechat-ocr.service 模板中的 __USER__、__HOME__ 替换为实际 Linux 用户和主目录；确认 DB 路径与 collector 相同，必要时修改。安装服务：

```bash
sudo install -m 644 /path/to/configured/wechat-ocr.service /etc/systemd/system/wechat-ocr.service
sudo systemctl daemon-reload
sudo systemctl start wechat-collector.service
sudo systemctl enable --now wechat-ocr.service
sudo systemctl start wechat-google-sync.timer
```

若未部署 Google 同步，跳过所有 Google 同步步骤。无需重启微信 Docker。

## 验证

在允许测试的群内发送一张图片。观察日志：

```bash
sudo journalctl -u wechat-collector -u wechat-ocr -f
```

SQLite 查询：

```sql
SELECT o.message_id,m.group_name,o.ocr_status,o.ocr_confidence,substr(o.ocr_text,1,100)
FROM image_ocr o JOIN messages m ON m.id=o.message_id
ORDER BY o.message_id DESC LIMIT 10;
```

同步后检查 Image_OCR 工作表；简报应关联 message_id，注明 OCR 置信度及可能的错识别。不要将低置信度识别结果当成已验证事实。

## 回滚

停止 collector、同步 timer/service 和 OCR；禁用 OCR 服务。恢复两个 .pre-v22a 服务备份，运行 daemon-reload 并重新启动原 collector 和 timer。不要用旧数据库覆盖新增消息；旧程序可以忽略新增表。

## 限制

仅尝试捕获新插入且完整可见的图片；不补采历史图片。默认每群每轮最多三张，左侧点击偏移157像素，可调整 --ocr-limit 和 --ocr-offset。仅支持可确认的新预览窗口，截图不是原图，可能含工具栏。SHA256 只去重完全相同截图；连续图片占位符仍可能导致漏采。OCR 最多三次尝试，UI 捕获失败不自动重试。原图本地保存，云端只同步识别文字和元数据。暂不自动清理任何数据；Image_OCR 全量刷新不适合长期无界增长。此公开版仅通过本地模拟测试，不保证所有设备及微信版本兼容。
