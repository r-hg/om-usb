"""E-P7 menu map (read only): real names for the menu cursor and the rows the PC must never open.

Source: menu-map.json and danger-list.json in the body's menus folder. They are read once, never written; their SHA-256 hashes are shown in the twin's log line.

Status word 32 on held 1102 (the menu map meta, docs/PROTOCOL.md): bits 0-7 the page, 8-15 the level (0 tab, 1 row,
2 inline picker), 16-31 the row's item ID at level 1, or the option value at level 2. The picker's own row is not in
the word, so the twin names it from the last row word on the same page (the camera walk: row 605, then its picker).

The danger list is a second, PC-side check on top of the helper's own key rule (which allows no OK in the menu and
RIGHT only on tab 81, row 605 and that picker's On): OK and RIGHT are refused on the PC on any danger row, before
anything is sent.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

LEVELS = {0: 'tab', 1: 'row', 2: 'picker'}


def split(word):
    """Status word 32 -> (page, level, item or value)."""
    word = int(word or 0)
    return word & 255, word >> 8 & 255, word >> 16 & 0xFFFF


class MenuMap:
    def __init__(self, folder):
        self.folder = Path(folder)
        raw_map = (self.folder / 'menu-map.json').read_bytes()
        raw_danger = (self.folder / 'danger-list.json').read_bytes()
        self.hashes = {'menu-map.json': hashlib.sha256(raw_map).hexdigest(),
                       'danger-list.json': hashlib.sha256(raw_danger).hexdigest()}
        data, danger = json.loads(raw_map.decode('utf-8')), json.loads(raw_danger.decode('utf-8'))
        self.target = data.get('meta', {}).get('firmware_target', '')
        self.pages = {}
        for p in data.get('pages', []):
            key = str(p.get('page_key', ''))
            if not key.isdigit():
                continue
            rows = {}
            for r in p.get('rows', []):
                if not isinstance(r.get('id'), int):
                    continue                          # a row without a numeric item ID can't match word 32
                values = {}
                for how in ('ok', 'right'):
                    act = r.get(how)
                    if isinstance(act, dict):
                        for v in act.get('values') or []:
                            if isinstance(v, dict) and isinstance(v.get('value'), int):
                                values.setdefault(v['value'], str(v.get('label', v['value'])))
                rows[int(r['id'])] = dict(label=str(r.get('label', r['id'])), values=values,
                                          danger=bool(r.get('danger')), reason=r.get('danger_reason'),
                                          category=r.get('danger_category'))
            self.pages[int(key)] = dict(title=str(p.get('title', key)), rows=rows)
        self.danger = {}
        for entry in danger.get('reachable', []) + danger.get('dormant_and_service', []):
            if isinstance(entry.get('id'), int):
                self.danger[entry['id']] = dict(label=entry.get('label', ''), page=entry.get('page'),
                                                     page_title=entry.get('page_title', ''),
                                                     category=entry.get('category', ''),
                                                     reason=entry.get('reason', ''))
        for pid, page in self.pages.items():         # rows the map itself marks dangerous count too
            for rid, row in page['rows'].items():
                if row['danger'] and rid not in self.danger:
                    self.danger[rid] = dict(label=row['label'], page=pid, page_title=page['title'],
                                            category=row['category'] or '', reason=row['reason'] or '')

    @classmethod
    def load(cls, folder):
        """-> (MenuMap or None, a note for the log)."""
        if not folder:
            return None, 'menu map: not configured (twin.json "menu_map")'
        try:
            m = cls(folder)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return None, 'menu map: not loaded (%s)' % exc
        return m, ('menu map: %d pages, %d danger rows (%s; menu-map.json %s, danger-list.json %s)'
                   % (len(m.pages), len(m.danger), m.target or 'no target', m.hashes['menu-map.json'][:8],
                      m.hashes['danger-list.json'][:8]))

    def row_of(self, word, last_row=None):
        """The row the cursor is on: the item at level 1; at level 2 the last row word on the same page."""
        page, level, item = split(word)
        if level == 1:
            return page, item
        if level == 2 and last_row:
            lp, ll, li = split(last_row)
            if lp == page and ll == 1:
                return page, li
        return page, None

    def describe(self, word, last_row=None):
        """'Shooting Menu 2 › Bracketing › On' for 0x00010251 after row 605; None when the page is not mapped."""
        if not word:
            return None
        page, level, item = split(word)
        p = self.pages.get(page)
        if p is None:
            return None
        parts = [p['title']]
        _, rid = self.row_of(word, last_row)
        row = p['rows'].get(rid) if rid is not None else None
        if level == 1:
            parts.append(row['label'] if row else 'row %d (not in the map)' % item)
        elif level == 2:
            parts.append(row['label'] if row else 'picker')
            value = row['values'].get(item) if row else None
            parts.append(value if value is not None else 'value %d' % item)
        text = ' › '.join(parts)
        if row and rid in self.danger:
            text += ' (danger row: %s)' % (self.danger[rid]['category'] or 'blocked')
        return text

    def danger_row(self, word, last_row=None):
        """The danger-list entry for the row under the cursor (level 1, or a picker's row), or None."""
        page, rid = self.row_of(word, last_row)
        if rid is None:
            return None
        d = self.danger.get(rid)
        if d is None:
            return None
        return dict(d, id=rid)
