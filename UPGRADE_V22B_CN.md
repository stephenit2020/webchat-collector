# V2.2B Beta：48 小时滚动保留

本版仅更换同步与维护逻辑，继续使用 V2.2A collector 和 OCR worker。默认不清理；必须显式使用 --apply。不要同时运行旧同步程序，不要在这些专用工作表中存放手工数据。

## 保留策略

- Messages / Image_OCR：按 UTC 采集时间，默认保留 48 小时（不是发送时间）；每 5 分钟同步时维护。已确认同步的过期记录从云端及本地删除。
- 首次出现的未同步旧消息先上传，在下一次成功同步时清理；仍在 queued 的 OCR 消息延迟清理。Google 请求失败、数据库身份不匹配、请求过大时不删除本地数据。
- SQLite 消息 ID 迁移为 AUTOINCREMENT，保留原有 ID 与群组去重锚点；Google 表使用紧凑行，不再以 ID+1 定位。Status!B3 保留高水位，允许数据库为空。
- Sync_Log 云端最多 200 条；本地过期日志清理但保留每群最新一条。过期 pending 快照和 recovery events 清理，group_state/recovery_state 不清理（最近窗口可能包含超过 48 小时的文字，避免重复采集）。
- 本地 ocr-images 仅清理超过保留时间、无 OCR 引用、名称匹配 SHA256 的 PNG/TMP。保留仍被其他消息引用的截图；不触碰微信原始缓存。SQLite 空闲页会重用，但文件大小不一定立即下降。不自动 VACUUM。
- 此功能不是安全擦除，备份、SQLite 空闲页、Google 版本历史及已发送邮件可能仍保留数据。

## 1. 停服务、备份、升级文件

在 Pi 上使用有权访问当前账号的用户执行。先确认路径；如果服务名称与你的安装不同，请调整。

```bash
cd ~/wechat-collector
sudo systemctl stop wechat-google-sync.timer wechat-google-sync.service
sudo systemctl stop wechat-collector.service wechat-ocr.service
umask 077
sqlite3 data/wechat_live.db ".backup data/wechat_before_v22b.db"
sudo cp /etc/systemd/system/wechat-google-sync.service /etc/systemd/system/wechat-google-sync.service.pre-v22b
cp image_ocr.py image_ocr.py.pre-v22b
```

在单独目录取得 v2.2b-retention 分支代码，然后仅复制以下文件（不要覆盖 env、数据库、私人密钥或其他配置）。

```bash
git clone --branch v2.2b-retention --single-branch https://github.com/stephenit2020/webchat-collector.git ~/wechat-v22b-src
cp ~/wechat-v22b-src/{retention_v22b.py,google_sync_v22b.py,image_ocr.py,test_v22b.py} ~/wechat-collector/
cd ~/wechat-collector
python3 -m unittest -v test_v22a test_v22b
python3 google_sync_v22b.py --db data/wechat_live.db --migrate
python3 google_sync_v22b.py --db data/wechat_live.db --retention-hours 48 --dry-run
```

迁移必须在所有数据库写入服务停止时执行。Dry run 只查询 SQLite，显示最多可清理的记录数，不访问 Google，也不删数据。检查结果后先重启采集与 OCR（若未部署 OCR，跳过对应服务），同步暂时保持停止：

```bash
sudo systemctl start wechat-collector.service wechat-ocr.service
```

## 2. 开启实际清理（确认后才做）

建议先在非生产测试表验证。生产启用前明确确认需要永久删除过期本地和当前工作表内的内容。不要对包含手工资料或其他程序数据的表运行。保持现有 Google 账号、Sheet ID、虚拟环境及 DB 路径不变。

```bash
sudo systemctl edit --full wechat-google-sync.service
```

将 ExecStart 中原本的 google_sync_v22a.py 改为 google_sync_v22b.py，追加 --retention-hours 48 --apply，保留原有 Python、DB 等参数。例如（路径仅为示例）：

```ini
ExecStart=/home/USER/wechat-collector/.venv/bin/python /home/USER/wechat-collector/google_sync_v22b.py --db /home/USER/wechat-collector/data/wechat_live.db --retention-hours 48 --apply
```

```bash
sudo systemctl daemon-reload
sudo systemctl start wechat-google-sync.service
sudo journalctl -u wechat-google-sync.service -n 30 --no-pager
```

检查原 Google Sheet 的 Messages、Image_OCR、Status；新数据出现、旧数据消失后启动 timer：

```bash
sudo systemctl start wechat-google-sync.timer
systemctl list-timers --all | grep wechat
sqlite3 -header -column data/wechat_live.db "SELECT group_name,COUNT(*) AS total,MIN(collected_at) AS oldest,MAX(collected_at) AS newest FROM messages GROUP BY group_name;"
```

如果旧未同步消息存在，至少等下一轮成功同步才会清掉。OCR queued 的旧消息仍保留。ChatGPT 简报使用原表 ID，无需修改 schedule；报告应按时间而不是行号读取。

## 3. 暂停、回滚

停止 timer/service 即停止清理；不影响采集。恢复旧 collector/OCR 可以继续使用迁移后的 SQLite（保留 AUTOINCREMENT），但 **不要把旧 google_sync.py / google_sync_v22a.py 指向已压缩的 V2.2B 表**。若必须退回旧同步，建一个全新的专用 Sheet 并修改 google.env 的目标 ID。不要直接覆盖最新 SQLite 为旧备份，否则会丢失升级后新增的消息，源身份也会变化。确需恢复历史数据时单独打开备份并审查。备份含私人群聊，验证成功后按个人保留政策处置。

## 当前 Beta 限制

本地模拟测试通过，不代表实际 Google API 与真实 Pi 已通过验证。滚动数据采用单次原子 Sheets batchUpdate；超过 2 MB 请求安全上限时停止并保留数据，不会悄悄截断。失去 Google 连接会暂停清理，直到同步成功。专用四个 tab 的行数/值会整体重写，不能保留手工附加内容。若需要释放数据库物理磁盘空间，可在完整备份、停止所有数据库服务并确认足够临时空间后单独执行 VACUUM；不要定时高频 VACUUM。
