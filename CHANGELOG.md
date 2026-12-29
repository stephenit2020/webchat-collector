# Changelog

## V2.2B beta

- Opt-in rolling retention (48 hours default) after confirmed Sheets sync.
- Offline AUTOINCREMENT migration, compact atomic Sheets snapshot, safe OCR file cleanup.
- Retains unacknowledged messages for one successful sync and queued OCR until resolved.
- Adds dry-run, Chinese migration/rollback instructions and local failure-path tests.

## Collector V2.2A — OCR beta

- Add optional Pelorus preview capture and local Tesseract OCR worker.
- Store OCR status, confidence, text and screenshot hash against original message IDs.
- Refresh independent Image_OCR worksheet including delayed OCR results.
- Include six synthetic regression tests, service template, upgrade and rollback guide.
- Known limits: screenshot-based, bounded visible-image capture; no historical backfill or automatic retention; image placeholders can still be ambiguous.

## Collector V2.1.1

- Recover from repeated verified anchor failures by establishing a new checkpoint; retain uncertain snapshots locally.
- Add recovery state and event tables and configurable recovery threshold.

## v0.1.0 — Public preview

- Package Collector V2.1, optional SQLite-to-Sheets sync, Docker and systemd templates, Chinese PDF guides and optional ChatGPT task prompt.
- Require explicit group names; no real account credentials, chat data or user-specific identifiers included.
- Add English/Chinese README, privacy and licensing notices, synthetic regression tests and CI.
- Known limits: UI overlap is heuristic, history backfill is bounded, media contents and senders may be unavailable, pending gaps may require intervention, and new-device/end-to-end compatibility remains unverified.

