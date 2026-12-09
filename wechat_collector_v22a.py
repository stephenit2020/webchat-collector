#!/usr/bin/env python3
"""WeChat Selkies scrolling message collector V2.2A; standard library only."""
import argparse
import base64
import getpass
import json
import logging
import os
import re
import sqlite3
import ssl
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_GROUPS = []
BASE = 'https://127.0.0.1:3001/api/pelorus/'
LOG = logging.getLogger('wechat-collector')


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def walk(node):
    if isinstance(node, dict):
        yield node
        for child in node.get('children', []):
            yield from walk(child)


def lists(tree, name):
    return [n for n in walk(tree['tree']) if n.get('role') == 'list' and n.get('name') == name]


def items(tree, name):
    found = lists(tree, name)
    if len(found) != 1:
        raise RuntimeError(f'Expected exactly one {name} list; found {len(found)}')
    return [n for n in found[0].get('children', []) if n.get('role') == 'list item']


def chat_name(node):
    return node.get('name', '').split('\n', 1)[0].strip()


def selected_group(tree):
    selected = [chat_name(n) for n in items(tree, '会话') if n.get('states', {}).get('selected')]
    return selected[0] if len(selected) == 1 else None


def messages(tree):
    return [n['name'] for n in items(tree, '消息') if isinstance(n.get('name'), str) and n['name'].strip()]


def unread_banner(tree):
    return any(n.get('role') == 'button' and re.fullmatch(r'\d+条新消息', n.get('name', '')) for n in walk(tree['tree']))


def added(previous, current):
    """Return visible-sequence additions and status, not content-level dedup."""
    if not current:
        return [], 'empty'
    if not previous:
        return current, 'initial'
    # Largest suffix of last observed sequence matching the new prefix.
    for k in range(min(len(previous), len(current)), 0, -1):
        if previous[-k:] == current[:k]:
            return current[k:], 'overlap'
    # A view moved back or shrank: don't append old visible content.
    if any(previous[i:i+len(current)] == current for i in range(len(previous)-len(current)+1)):
        return [], 'older_view'
    # Unknown continuity: save, flag uncertainty rather than silently discard.
    return current, 'gap_possible'


class API:
    def __init__(self, user, password):
        self.auth = 'Basic ' + base64.b64encode(f'{user}:{password}'.encode()).decode()
        # Only fixed loopback URL; local Selkies has a self-signed cert.
        self.context = ssl._create_unverified_context()

    def request(self, path, payload=None):
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
        req = urllib.request.Request(BASE + path, data=data, headers={'Authorization': self.auth, 'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=20, context=self.context) as res:
            result = json.load(res)
        if isinstance(result, dict) and result.get('failed'):
            raise RuntimeError('Pelorus reported a tool failure; inspect locally if needed')
        return result

    def tool(self, name, **kwargs):
        # Deliberately no type, key, send, drag, launch, etc.
        if name not in {'look', 'click', 'scroll'}:
            raise ValueError('Unsupported tool')
        return self.request('tool', {'name': name, 'arguments': kwargs})

    def window(self):
        desktop = self.request('desktop')
        found = [w for w in desktop['windows'] if str(w.get('app_id','')).lower() == 'wechat' and w.get('mapped', True) and w.get('type') == 'normal' and w.get('title') in ('WeChat', '微信')]
        if len(found) != 1:
            raise RuntimeError('WeChat window unavailable or ambiguous; check login')
        return found[0]

    def tree(self, wid):
        return self.request(f'window/{wid}/tree')

    def open_group(self, group):
        w = self.window(); wid = w['id']
        look = self.tool('look', window=wid)
        tree = self.tree(wid)
        candidates = [n for n in items(tree, '会话') if chat_name(n) == group]
        if len(candidates) != 1:
            raise RuntimeError(f'{group}: not uniquely visible in chat list')
        if selected_group(tree) != group:
            # Prefer an unambiguous matching accessibility reference. Otherwise
            # use known chat-list geometry only when no matching ref was returned.
            text = look.get('text', '') if isinstance(look, dict) else str(look)
            refs = set()
            for line in str(text).splitlines():
                m = re.search(r'\[(e\d+)\]', line)
                if m and re.search(r'(?<!\S)' + re.escape(group) + r'(?=$|\s|[（(：:])', line[m.end():].strip()):
                    refs.add(m.group(1))
            if len(refs) > 1:
                raise RuntimeError(f'{group}: ambiguous look references')
            if refs:
                self.tool('click', ref=next(iter(refs)))
            else:
                b = candidates[0].get('bounds'); area = lists(tree, '会话')[0].get('bounds')
                if not b or not area or w.get('scale', 1) != 1:
                    raise RuntimeError('Cannot safely locate chat-list row')
                x, y = b['x'] + b['w']//2, b['y'] + b['h']//2
                if not (area['x'] <= x < area['x'] + area['w'] and area['y'] <= y < area['y'] + area['h']):
                    raise RuntimeError('Chat row is outside the visible list')
                current = self.window()
                if current['id'] != wid or not current.get('focused'):
                    raise RuntimeError('WeChat is not focused; refusing coordinate click')
                self.tool('click', at=[x, y])
        time.sleep(1.5)
        for _ in range(6):
            tree = self.tree(wid)
            # Verify selection and independent header, never collect another chat.
            header = any(n.get('role') == 'label' and re.fullmatch(re.escape(group) + r'\s*[（(]\d+[）)]', n.get('name', '')) for n in walk(tree['tree']))
            if selected_group(tree) == group and header and len(lists(tree, '消息')) == 1:
                return tree
            time.sleep(1)
        raise RuntimeError(f'{group}: selected chat/header could not be verified')


    def checked_tree(self, group, wid):
        tree = self.tree(wid)
        if selected_group(tree) != group or len(lists(tree, '消息')) != 1:
            raise RuntimeError('Chat changed or message list unavailable; aborting capture')
        header = any(n.get('role') == 'label' and re.fullmatch(re.escape(group) + r'\s*[（(]\d+[）)]', n.get('name', '')) for n in walk(tree['tree']))
        if not header:
            raise RuntimeError('Group header could not be verified')
        return tree

    def scroll_chat(self, group, tree, direction, amount=2):
        wid = tree['id']
        w = self.window()
        if w['id'] != wid or not w.get('focused') or w.get('scale', 1) != 1:
            raise RuntimeError('WeChat focus or scale changed; refusing scroll')
        tree = self.checked_tree(group, wid)
        b = lists(tree, '消息')[0].get('bounds')
        if not b or b['w'] < 20 or b['h'] < 20:
            raise RuntimeError('Message list has no usable bounds')
        self.tool('scroll', at=[b['x']+b['w']//2, b['y']+b['h']//2], direction=direction, amount=amount)
        time.sleep(0.8)
        return self.checked_tree(group, wid)


def view_signature(tree):
    return [(n.get('name'), n.get('bounds')) for n in items(tree, '消息')]


def overlap(left, right):
    for k in range(min(len(left), len(right)), 0, -1):
        if left[-k:] == right[:k]:
            return k
    return 0


def merge_pages(older, newer):
    # Views are ordered oldest to newest. Retain repeated messages inside pages.
    if not older:
        return None
    if not newer:
        return older[:]
    k = overlap(older, newer)
    if k:
        return older + newer[k:]
    return None


def known_suffix(previous, current):
    # Find longest suffix of previous in the merged capture. Prefer its latest
    # occurrence only if unambiguous; identical repeated sequences are uncertain.
    for k in range(min(len(previous), len(current)), 0, -1):
        needle = previous[-k:]
        hits = [i+k for i in range(len(current)-k+1) if current[i:i+k] == needle]
        if len(hits) == 1:
            return hits[0], k
        if hits:
            return None, 0
    return None, 0


def capture(api, group, previous, pages, down_pages, steps):
    started = time.monotonic()
    tree = api.open_group(group)
    current = messages(tree)
    if not current:
        time.sleep(2)
        tree = api.checked_tree(group, tree['id'])
        current = messages(tree)
    if not current:
        return [], ['unread_banner'] if unread_banner(tree) else [], 0, False, []
    flags = []
    # First move to the newest visible messages. Two stable reads reduce the
    # chance of mistaking delayed loading for the bottom; not proof of bottom.
    stable = 0
    bottom = False
    for _ in range(down_pages):
        nxt = api.scroll_chat(group, tree, 'down', amount=max(steps, 3))
        observed = messages(nxt)
        if not observed:
            flags.append('empty_during_down')
            break
        stable = stable+1 if view_signature(nxt) == view_signature(tree) else 0
        tree, current = nxt, observed
        if stable >= 2 and not unread_banner(tree):
            bottom = True
            break
    if not bottom:
        flags.append('bottom_unverified')
    if unread_banner(tree):
        flags.append('unread_banner')
    LOG.info('%s: bottom_verified=%s elapsed=%.1fs', group, bottom, time.monotonic()-started)
    newest = current[:]
    merged = newest[:]
    count = 0
    stable = 0
    for _ in range(pages):
        end, strength = known_suffix(previous, merged)
        if previous and end is not None and strength >= min(2, len(previous)):
            break
        nxt = api.scroll_chat(group, tree, 'up', amount=steps)
        older = messages(nxt)
        count += 1
        if older == current:
            stable = stable+1 if view_signature(nxt) == view_signature(tree) else 0
            tree = nxt
            if stable >= 2:
                break
            continue
        stable = 0
        combined = merge_pages(older, merged)
        if combined is None:
            flags.append('page_overlap_missing')
            break
        tree, current, merged = nxt, older, combined
    end, strength = known_suffix(previous, merged)
    if previous and end is None:
        flags.append('anchor_missing')
    elif len(previous) > 1 and strength == 1:
        flags.append('weak_anchor')
    if not previous and count == pages:
        flags.append('initial_backfill_limit')
    LOG.info('%s: backfill_pages=%d anchor_strength=%d elapsed=%.1fs', group, count, strength, time.monotonic()-started)
    # Leave the chat near its newest messages after backfill. A following cycle
    # captures any new arrivals during this operation.
    if count:
        restore_stable = 0
        restored = False
        for _ in range(down_pages):
            nxt = api.scroll_chat(group, tree, 'down', amount=max(steps, 3))
            restore_stable = restore_stable + 1 if view_signature(nxt) == view_signature(tree) else 0
            tree = nxt
            if restore_stable >= 2 and not unread_banner(tree):
                restored = True
                break
        if not restored:
            flags.append('restore_bottom_unverified')
    return merged, flags, count, bottom, newest


def save_v2(db, group, current, flags, bottom, newest=None, recovery_after=3, inserted=None):
    row = db.execute('SELECT last_view FROM group_state WHERE group_name=?', (group,)).fetchone()
    previous = json.loads(row[0]) if row else []
    ts = now()
    new = []
    advance = False
    pending = False
    if not current:
        status = 'empty'
    elif not bottom:
        status, pending = 'deferred_bottom', True
    elif not previous:
        if 'page_overlap_missing' in flags:
            status, pending = 'pending_gap', True
        else:
            new, status, advance = current, 'initial', True
    else:
        end, strength = known_suffix(previous, current)
        if end is not None and strength >= min(2, len(previous)):
            new, status, advance = current[end:], 'overlap', True
        elif any(previous[i:i+len(current)] == current for i in range(len(previous)-len(current)+1)):
            status = 'older_view'
        else:
            # Preserve the uncertain snapshot separately; never move checkpoint.
            status, pending = 'pending_gap', True
    # Persistent, per-group recovery counter. Only verified, nonempty newest
    # views qualify. No uncertain historical messages are promoted to messages.
    # A new checkpoint is established after repeated failures, not after a
    # single transient UI problem. All uncertain snapshots remain in SQLite.
    newest = list(newest or [])
    eligible = (status == 'pending_gap' and bottom and bool(newest)
                and current[-len(newest):] == newest
                and not set(flags).intersection({'unread_banner', 'bottom_unverified',
                    'empty_during_down', 'restore_bottom_unverified'}))
    streak = 0
    if eligible:
        prior = db.execute('SELECT consecutive FROM recovery_state WHERE group_name=?', (group,)).fetchone()
        streak = (prior[0] if prior else 0) + 1
        if recovery_after and streak >= recovery_after:
            status, advance = 'gap_rebaseline', True
            LOG.warning('%s: recovery after %d failed captures; uncertain history retained in pending_captures, not exported', group, streak)
    status = '+'.join(dict.fromkeys([status]+flags))
    with db:
        if eligible and not advance:
            db.execute('INSERT INTO recovery_state VALUES (?,?) ON CONFLICT(group_name) DO UPDATE SET consecutive=excluded.consecutive', (group, streak))
        else:
            db.execute('DELETE FROM recovery_state WHERE group_name=?', (group,))
        for text in new:
            cur = db.execute('INSERT INTO messages(group_name,content,collected_at,capture_status) VALUES (?,?,?,?)', (group,text,ts,status))
            if inserted is not None: inserted.append((cur.lastrowid,text))
        if status.startswith('gap_rebaseline'):
            db.execute('INSERT INTO recovery_events(group_name,collected_at,previous_view,new_view,status) VALUES (?,?,?,?,?)', (group, ts, json.dumps(previous, ensure_ascii=False), json.dumps(newest[-100:], ensure_ascii=False), status))
        if advance:
            db.execute('INSERT INTO group_state VALUES (?,?) ON CONFLICT(group_name) DO UPDATE SET last_view=excluded.last_view', (group, json.dumps((newest if status.startswith('gap_rebaseline') else current)[-100:], ensure_ascii=False)))
        if pending:
            payload = json.dumps(current, ensure_ascii=False)
            db.execute('''INSERT INTO pending_captures(group_name,first_seen,last_seen,status,snapshot,attempts)
                VALUES (?,?,?,?,?,1) ON CONFLICT(group_name,snapshot) DO UPDATE SET
                last_seen=excluded.last_seen,status=excluded.status,attempts=pending_captures.attempts+1''', (group, ts, ts, status, payload))
        db.execute('INSERT INTO sync_log(group_name,collected_at,visible_count,new_count,status) VALUES (?,?,?,?,?)', (group, ts, len(current), len(new), status))
    return len(new), status


def open_db(path):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(path)
    db.executescript('''
      CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY, group_name TEXT NOT NULL, content TEXT NOT NULL,
        collected_at TEXT NOT NULL, sender TEXT, message_time TEXT, capture_status TEXT NOT NULL
      );
      CREATE TABLE IF NOT EXISTS group_state (group_name TEXT PRIMARY KEY, last_view TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS sync_log (
        id INTEGER PRIMARY KEY, group_name TEXT NOT NULL, collected_at TEXT NOT NULL,
        visible_count INTEGER NOT NULL, new_count INTEGER NOT NULL, status TEXT NOT NULL
      );
      CREATE TABLE IF NOT EXISTS pending_captures (
        id INTEGER PRIMARY KEY, group_name TEXT NOT NULL, first_seen TEXT NOT NULL,
        last_seen TEXT NOT NULL, status TEXT NOT NULL, snapshot TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 1, UNIQUE(group_name,snapshot)
      );
      CREATE TABLE IF NOT EXISTS recovery_state (
        group_name TEXT PRIMARY KEY, consecutive INTEGER NOT NULL
      );
      CREATE TABLE IF NOT EXISTS recovery_events (
        id INTEGER PRIMARY KEY, group_name TEXT NOT NULL, collected_at TEXT NOT NULL,
        previous_view TEXT NOT NULL, new_view TEXT NOT NULL, status TEXT NOT NULL
      );
      CREATE INDEX IF NOT EXISTS idx_messages_group_time ON messages(group_name, collected_at);
    ''')
    return db


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--group', action='append', help='Exact pinned group name; repeat for multiple groups')
    p.add_argument('--once', action='store_true', help='Collect one cycle and stop')
    p.add_argument('--interval', type=int, default=30, help='Seconds to wait after a cycle')
    p.add_argument('--backfill-pages', type=int, default=30, help='Maximum upward scrolls per group')
    p.add_argument('--down-pages', type=int, default=30, help='Maximum downward scrolls per pass')
    p.add_argument('--scroll-steps', type=int, default=1, help='Wheel steps per upward scroll')
    p.add_argument('--db', type=Path, default=Path(__file__).resolve().parent / 'data' / 'wechat.db')
    p.add_argument('--recovery-after', type=int, default=3, help='Consecutive verified gap captures before rebaseline; 0 disables recovery')
    p.add_argument('--inspect-json', type=Path, help='Offline parser test; no network or DB writes')
    p.add_argument('--ocr', action='store_true', help='Enable image capture')
    p.add_argument('--ocr-offset', type=int, default=157)
    p.add_argument('--ocr-limit', type=int, default=3)
    args = p.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    if args.inspect_json:
        tree = json.loads(args.inspect_json.read_text())
        print('Selected group:', selected_group(tree))
        print('Visible messages:', len(messages(tree)))
        print('Unread banner:', unread_banner(tree))
        return 0
    if not 1 <= args.backfill_pages <= 200 or not 2 <= args.down_pages <= 200 or not 1 <= args.scroll_steps <= 8:
        p.error('Invalid scroll limits')
    if args.recovery_after < 0 or args.recovery_after == 1:
        p.error('--recovery-after must be 0 or at least 2')
    if args.interval < 5:
        p.error('--interval must be at least 5')
    groups = list(dict.fromkeys(args.group or DEFAULT_GROUPS))
    if not groups: p.error("Specify at least one --group")
    api = API(os.environ.get('WECHAT_WEB_USER', 'admin'), os.environ.get('WECHAT_WEB_PASSWORD') or getpass.getpass('Selkies web password: '))
    db = open_db(args.db)
    if args.ocr:
        import image_ocr
        image_ocr.init(db)
    try:
        while True:
            failed = False
            for group in groups:
                try:
                    row = db.execute('SELECT last_view FROM group_state WHERE group_name=?', (group,)).fetchone()
                    previous = json.loads(row[0]) if row else []
                    current, flags, pages, bottom, newest = capture(api, group, previous, args.backfill_pages, args.down_pages, args.scroll_steps)
                    inserted = []
                    count, status = save_v2(db, group, current, flags, bottom, newest, args.recovery_after, inserted)
                    if args.ocr:
                        try:
                            image_ocr.capture_new(api, db, group, current, newest, inserted, status, args.db.parent / 'ocr-images', args.ocr_offset, args.ocr_limit)
                        except Exception as exc:
                            LOG.error('%s: OCR capture failed: %s', group, exc)
                    LOG.info('%s: captured=%d added=%d pages=%d status=%s', group, len(current), count, pages, status)
                    if flags or status.startswith(('gap_rebaseline', 'pending_gap', 'deferred_bottom')):
                        LOG.warning('%s: review capture status; completeness not guaranteed', group)
                    if status.startswith(('deferred_bottom', 'pending_gap', 'gap_rebaseline')):
                        failed = True
                except Exception as exc:
                    failed = True
                    LOG.error('%s: %s', group, exc)
                    with db:
                        db.execute('DELETE FROM recovery_state WHERE group_name=?', (group,))
                        db.execute('INSERT INTO sync_log(group_name,collected_at,visible_count,new_count,status) VALUES (?,?,0,0,?)', (group, now(), 'error'))
            if args.once:
                return int(failed)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        LOG.info('Stopped')
        return 0
    finally:
        db.close()


if __name__ == '__main__':
    raise SystemExit(main())
