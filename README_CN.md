# 微信群 AI 信息简报

**V2.2B Beta：** 新增可选 48 小时滚动清理；详细见 [V2.2B 升级指南](UPGRADE_V22B_CN.md)。必须先备份、迁移、dry-run，再显式开启清理。

[English](README.md) · [安装部署指南（PDF）](Setup_Guide_CN.pdf) · [日常使用指南（PDF）](User_Guide_CN.pdf)

基于 Raspberry Pi、Docker、Python、SQLite、Google Sheets 和 ChatGPT 的自托管微信群信息采集与自动简报工具。

**公开预览版 v0.1.0（Collector V2.1）**。非腾讯官方项目，不提供官方微信接口，不破解微信数据库，不发送微信群消息。

## 新增：Collector V2.2A OCR Beta

V2.1.1 增加重复锚点失败后的恢复机制，保留不确定快照。V2.2A 可选启用图片预览截图、本地 Tesseract 中英文 OCR、独立 Worker、SHA256 去重，并将识别文字及状态同步至 Image_OCR 工作表。原有 Messages 保持不变。

详见 [OCR 升级及回滚指南](UPGRADE_V22A_CN.md)。运行 `python3 -m unittest -v test_v22a` 可执行六项本地测试。原 PDF 指南仍适用于 V2.1 基础部署；OCR 仅捕获能够可靠关联的新可见图片，暂不清理历史数据。原图不上传云端。

## 工作原理

```mermaid
flowchart LR
    A[微信桌面] -->|Pelorus API| B[Python 采集]
    B --> C[(SQLite)]
    C -->|可选同步| D[私有 Google Sheets]
    D --> E[ChatGPT 定时简报]
    E --> F[ChatGPT / 可选邮件]
```

## 安装部署

推荐 Pi 4/5（至少 4GB RAM）、64 位 Raspberry Pi OS、可靠电源与存储、SSH、Docker Compose v2、Python 3.9+。需要自己的微信账号；云同步与 AI 简报均为可选。当前解析逻辑依赖简体中文界面和兼容的 Pelorus API。

1. 下载部署包 `Wechat_Pi_Setup_CN.zip` 或获取本仓库根目录文件。按照 [安装指南](Setup_Guide_CN.pdf) 准备 Pi，把文件放在 `~/wechat-collector`。GitHub 自动生成的源码 ZIP 与指南中的部署 ZIP 目录结构不同，解压时需注意。
2. 配置 Docker，替换 UID/GID、密码和时区。仅绑定本机端口，通过 SSH 隧道访问微信；登录后置顶有权采集的群。
3. 创建 `collector.env`，在 Pi 上测试：

   ```bash
   cd ~/wechat-collector
   python3 -u wechat_collector_v21.py --once --group "群名A" \
     --db data/wechat_live.db --scroll-steps 1 --backfill-pages 5
   ```

4. 修改 systemd 模板内的用户、HOME 路径、群名等占位符；先完成本地验收，再启动后台服务。一个微信桌面只运行一个采集程序。
5. 如需 Google Sheets 同步，创建专用 Service Account 和私有表格，按指南授权 Editor、配置 JSON 密钥、虚拟环境及 `google.env`，先进行 dry-run，再启动同步服务和 Timer。
6. 如需 AI 简报，使用 [ChatGPT 定时任务模板](ChatGPT_Task_Prompt_CN.txt)，填写自己的表格地址、时区和可选邮箱。需要可用的 Google Drive 连接与定时任务功能；邮件发送取决于 Gmail 授权、无人值守运行权限及实际验证结果。

## 日常维护

默认服务配置每轮等待 15 秒；安静群可试用 60 秒，观察 `pending_gap` 和 `anchor_missing` 再调整。实际检查周期还包括各群处理时间。Google 同步约每 5 分钟执行一次。新增群时修改 service 的 `--group` 参数，执行 `systemctl daemon-reload` 后重启 Collector。详见 [日常使用指南](User_Guide_CN.pdf)。

## 测试与限制

```bash
python3 -m unittest discover -s tests -v
```

测试使用模拟数据和临时 SQLite，不需要真实账号。V2.1 通过窗口读取文本并依据重叠内容判断新增消息，因此无法保证不漏采、不重复。图片、视频通常只有占位文字，发送人及原始发送时间可能无法获得；采集时间不是发送时间。异常快照保留本地，不同步至正式表格；历史锚点丢失可能导致采集持续暂停。同步成功并不等于采集完整。分享版尚未在另一台全新 Pi 完成独立端到端实测。

## 隐私与安全

只处理有权采集且获得适当同意的群聊；遵守当地法律及平台条款。云端同步和 AI 分析会将聊天数据传出 Pi，不得未经授权上传或转发单位内部、私人或敏感资料。不要提交数据库、微信配置目录、密码、JSON 密钥、真实群名或日志。详见 [SECURITY.md](SECURITY.md)。

感谢上游 [wechat-selkies](https://github.com/nickrunning/wechat-selkies) 提供微信容器及 Pelorus API；本仓库不包含其容器镜像或微信客户端。参见 [第三方声明](THIRD_PARTY_NOTICES.md) 与 [MIT License](LICENSE)。

