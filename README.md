# WeChat Group Digest

[简体中文](README_CN.md) · [Chinese setup guide](Setup_Guide_CN.pdf) · [Chinese user guide](User_Guide_CN.pdf)

Self-hosted WeChat group message collection and AI-powered daily digests for Raspberry Pi. Collect text from the logged-in desktop interface, store it locally, optionally sync to a private Google Sheet, and generate a digest using a supported ChatGPT scheduled task.

**Public preview — v0.1.0.** Collector V2.1. Not affiliated with Tencent, Google or OpenAI. This is not an official WeChat API client.

## V2.2B rolling retention beta (opt-in)

See [V2.2B upgrade guide (Chinese)](UPGRADE_V22B_CN.md). Adds a 48-hour rolling SQLite/Sheets retention window, permanent non-reused message IDs, and safe unreferenced screenshot cleanup after successful synchronization. Dry-run is local only; explicit --apply is required. Never run the legacy exporter on compacted V2.2B tabs.

## Collector V2.2A OCR beta

The original V2.1 setup below remains available. V2.1.1 adds bounded recovery after repeated verified gaps; uncertain snapshots remain local. V2.2A adds optional image capture via the Pelorus preview window, a separate Tesseract OCR worker, SHA256 screenshot deduplication and an independent Image_OCR sheet joined by message_id.

See [OCR upgrade and rollback guide (Chinese)](UPGRADE_V22A_CN.md). Install Tesseract with Simplified Chinese and English language packs. Enable capture using `wechat_collector_v22a.py --ocr` with your existing group and database arguments. Configure the OCR service template and optional `google_sync_v22a.py`. Run `python3 -m unittest -v test_v22a` for the six local OCR tests.

This beta does not guarantee complete image capture: only newly inserted, fully visible and reliably matched images are attempted. Screenshots remain local; OCR text and metadata can be synchronized to a private sheet. Automatic retention is not implemented in V2.2A. The existing PDF guides cover V2.1, not the OCR beta.

## Architecture

```mermaid
flowchart LR
    A[WeChat desktop / Selkies] -->|Pelorus UI API| B[Python collector]
    B --> C[(SQLite)]
    C -->|Optional timer| D[Private Google Sheets]
    D --> E[ChatGPT scheduled digest]
    E --> F[ChatGPT / optional authorized Gmail]
```

- Local collection uses only Python's standard library; no database decryption or message-sending functionality.
- Configurable groups, polling intervals, text-overlap detection and a separate pending-capture table for uncertain records.
- Google Sheets sync uses stable row IDs, a source identity and RAW writes to avoid formula interpretation.
- Independent systemd services keep collection and optional cloud synchronization separate.

## Quick start

Requirements: 64-bit Raspberry Pi OS, Python 3.9+, Docker Engine and Compose v2, SSH access, a WeChat account, and authorized group conversations. Pi 4/5 with at least 4 GB RAM recommended. The interface parser currently expects Simplified Chinese labels, visible pinned group rows and a compatible Pelorus API. The upstream container image is not bundled.

1. Obtain this repository's **flat root directory** or the `Wechat_Pi_Setup_CN.zip` deployment archive from the release. Follow the [setup guide](Setup_Guide_CN.pdf) to prepare Docker and copy the files into `~/wechat-collector`. The archive name in the guide refers to the deployment archive, not GitHub's automatically generated source ZIP.
2. Configure `docker.env.example` as the Docker project's private `.env`. Replace passwords, UID/GID and timezone. Keep the container bound to loopback and use SSH port forwarding. Log in to WeChat and pin your authorized test groups.
3. Configure `collector.env` using the template. From `~/wechat-collector`, test a single group (replace the example name):

   ```bash
   python3 -u wechat_collector_v21.py --once --group "群名A" \
     --db data/wechat_live.db --scroll-steps 1 --backfill-pages 5
   ```

4. Configure the systemd templates using your own Linux username, home directory and exact group names. Start only one collector per WeChat desktop. See the guide for commands and verification.
5. Optionally enable Google Sheets API, create a dedicated service account, and share a new private spreadsheet with its email as Editor. Store its JSON key locally with mode `600`; never commit it. Install `requirements.txt` in a virtual environment and configure `google.env`. Test with `google_sync.py --dry-run`, then start the sync service and timer as documented.
6. Optionally use [the Chinese task prompt](ChatGPT_Task_Prompt_CN.txt) to configure twice-daily summaries in ChatGPT, replacing the URL, timezone and optional email address. Google Drive and scheduled-task access are required; unattended email sending depends on connected Gmail permissions and may need approval. No OpenAI API key is used by these scripts.

## Configuration and operations

The systemd service template uses `--interval 15` (seconds **after a complete cycle**), `--scroll-steps 1` and `--backfill-pages 10`. For quiet groups, 60 seconds is a reasonable trial; decrease if overlap or gap issues increase. A busy group or slow API call can delay other groups. See the [user guide](User_Guide_CN.pdf) for adding groups, logs, SQL checks, backups and troubleshooting.

| File | Purpose |
| --- | --- |
| `wechat_collector_v21.py` | UI collector and SQLite storage |
| `google_sync.py` | Optional incremental Sheets export |
| `compose.yaml`, `docker.env.example` | Upstream container configuration |
| `collector.env.example`, `google.env.example` | Local credential/config templates |
| `*.service`, `*.timer` | systemd deployment templates; replace placeholders |
| `Setup_Guide_CN.pdf`, `User_Guide_CN.pdf` | Chinese deployment and operations manuals |
| `ChatGPT_Task_Prompt_CN.txt` | Optional scheduled digest instructions |

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Tests use synthetic data and temporary local databases. No WeChat, Google or ChatGPT credentials are required. CI runs these tests on GitHub. The original workflow was used on a Raspberry Pi, but this generalized release has not been independently tested from scratch on another Pi. Live integration, unattended email delivery and compatibility with future upstream versions are not guaranteed.

## Limitations and privacy

UI collection is best effort, not a complete archive. Time labels and media placeholders may appear as records; sender and original message time can be unavailable. Collection timestamps are not send times. Repeated text, scrolling and chat changes can cause gaps or duplicates. An unresolved `pending_gap` or `anchor_missing` can prevent further reliable collection for that group; pending captures are kept locally and excluded from Sheets. A healthy sync does not prove collection completeness. Review the `Status` tab and logs.

Use only conversations you are authorized to process, with appropriate participant consent, and comply with applicable laws and service terms. Cloud sync and AI analysis transfer conversation data outside your Pi. Do not upload sensitive, confidential or workplace conversations without authorization. See [SECURITY.md](SECURITY.md). The loopback API uses a self-signed certificate; the collector disables certificate verification only for its fixed local URL. Do not expose that service to the internet. Keep secrets and the WeChat profile out of Git and backups shared with others.

## Credits

Depends on [nickrunning/wechat-selkies](https://github.com/nickrunning/wechat-selkies), an MIT-licensed project providing the Selkies desktop and Pelorus API. This repository does not redistribute its container or the proprietary WeChat client. Other components include Python, SQLite, Docker, gspread and Google Sheets. Their respective licenses and service terms apply. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Project source: MIT (see [LICENSE](LICENSE)). Review your rights to publish before making a public fork or release.

