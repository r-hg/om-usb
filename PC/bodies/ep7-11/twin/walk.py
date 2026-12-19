"""Go through the camera's menus with the buttons only: script steps `tab N` and `walk`.

Nothing is chosen. A row is opened with OK and left with MENU, which goes back one level. Rows the kit blocks (format, reset, erase,
pairing, firmware ...) are only passed over. A row the kit doesn't know (custom firmware) gets its picture saved and isn't opened. Each tab's picture is compared before and after, so a changed value shows up."""
import time
from PIL import Image
from compose import compare
MENU, SHOOTING = 0x1102, 0x0108


class WalkError(Exception):
    pass


class Walk:
    def __init__(self, engine, log=lambda text: None):
        from pc.buttons import RISK, menu_focus
        from body import P
        self.e, self.log, self.risk, self.tabs, self.focus, self.snap = engine, log, set(RISK), list(P['tabs']), menu_focus, None
        self.rows_seen, self.opened, self.blocked, self.new, self.stuck, self.problems, self.changed = [], [], [], [], [], [], []

    # -- where are we
    def where(self):
        """(screen, page, level, item) from a fresh status. The row reads 0 for about 0.1 s while the highlight moves: look again."""
        end = time.monotonic() + .8
        while True:
            r = self.e.status()
            if not r.ok:
                raise WalkError('status unanswered: %s' % r.reason)
            w = int(r.value.cursor or 0)
            if w or r.value.screen != MENU or time.monotonic() > end:
                break
            time.sleep(.04)
        return r.value.screen, w & 255, w >> 8 & 255, w >> 16

    def press(self, name, test=None, seconds=2.5):
        """One press, then wait until the camera shows it (test) or the cursor moved."""
        before = self.where()
        r = self.e.key(name)
        if not r.ok:
            raise WalkError('%s refused at %s: %s' % (name, self.text(before), r.reason))
        end = time.monotonic() + seconds
        while True:
            now = self.where()
            if (test(now) if test else now != before) or time.monotonic() >= end:
                return now
            time.sleep(.05)

    @staticmethod
    def text(w):
        return 'screen %04X page %d level %d row %d' % w

    # -- moves
    def open(self):
        w = self.where()
        if w[0] != MENU:
            if w[0] != SHOOTING:
                raise WalkError('the menu opens from the shooting screen; this is %s' % self.text(w))
            w = self.press('MENU', lambda n: n[0] == MENU and n[1], 6)
        if w[0] != MENU or not w[1]:
            raise WalkError('the menu did not open: %s' % self.text(w))
        return w

    def close(self):
        if self.where()[0] != SHOOTING:
            w = self.press('S1', lambda n: n[0] == SHOOTING, 6)
            if w[0] != SHOOTING:
                raise WalkError('the menu did not close: %s' % self.text(w))

    def tab(self, page):
        """To a menu tab, whichever one the camera opened on."""
        if page not in self.tabs:
            raise WalkError('tab must be one of %s' % ', '.join(map(str, self.tabs)))
        w = self.open()
        if w[2] > 1:                                    # a value list: leave it without choosing
            self.close()
            w = self.open()
        for _ in range(4):                              # the menu can open deep in a sub-page: LEFT goes up one level [camera]
            if w[2] != 1:
                break
            n = self.press('LEFT', seconds=1.5)
            w = self.press('MENU') if n == w and w[1] not in self.tabs else n
        for _ in range(2 * len(self.tabs)):
            if w[1] == page and w[2] == 0:
                return w
            if w[1] not in self.tabs or w[2]:
                break
            w = self.press('DOWN' if self.tabs.index(page) > self.tabs.index(w[1]) else 'UP')
        raise WalkError('tab %d not reached: %s' % (page, self.text(w)))

    def row(self, page, item):
        """Back to one row after something closed the menu. The camera remembers the last row, so look both ways."""
        self.tab(page)
        w = self.press('RIGHT', lambda n: n[2] == 1)
        for way in ('UP', 'DOWN'):
            seen = set()
            while w[1:] != (page, 1, item) and w not in seen and len(seen) < 40:
                seen.add(w)
                n = self.press(way, seconds=.6)
                if n[1] != page:                            # over the edge, into the next tab: step back and look the other way
                    n = self.press('DOWN' if way == 'UP' else 'UP')
                    if n != w:
                        raise WalkError('lost the place on page %d: %s' % (page, self.text(n)))
                w = n
            if w[1:] == (page, 1, item):
                return
        raise WalkError('row %d on page %d not found again' % (item, page))

    def list_rows(self, page, w):
        """The rows of the list the cursor is in, top to bottom, ending on the first one. Works with lists that stop or go round."""
        def along(way, w):
            out = [w[3]]
            while len(out) < 60:
                n = self.press(way, seconds=.6)
                if n[0] == MENU and n[1] != page and n[2] <= 1:    # past the end the camera goes on to the next tab, or Custom section: step back
                    n = self.press('DOWN' if way == 'UP' else 'UP')
                    if n == w:
                        return out, n
                if n[1:3] != (page, 1):
                    raise WalkError('left the list on page %d: %s' % (page, self.text(n)))
                if n == w or n[3] in out:
                    return out, n
                out.append(n[3])
                w = n
            raise WalkError('page %d has too many rows' % page)
        up, w = along('UP', w)
        rows, w = along('DOWN', w)
        for _ in rows:
            if w[3] == rows[0]:
                return rows
            w = self.press('UP', seconds=.6)
        if w[3] == rows[0]:
            return rows
        raise WalkError('the first row was not reached again: %s' % self.text(w))

    def visit(self, page, item, deep):
        """Open one row, note what it shows, go back with MENU."""
        here = (page, 1, item)
        w = self.press('OK', seconds=1.5)
        if w[1:] == here and w[0] == MENU:
            self.problems.append('row %d on page %d did nothing on OK' % (item, page))
            return
        time.sleep(.15)
        w = self.where()
        if w[0] not in (MENU, SHOOTING):            # a page of its own. Can the PC close it?
            r = self.e.key('S1')
            if not r.ok:
                self.stuck.append((page, item, '%04X' % w[0]))
                self.picture(self.snap, 'stuck-%d-%d' % (page, item))
                self.by_hand(page, item, w)
            self.opened.append(dict(page=page, row=item, shows=self.text(w), rows=[], closed_by='PC' if r.ok else 'hand'))
            self.close()
            self.row(page, item)
            return
        under = []
        if w[0] == MENU and w[2] == 1 and w[1] != page:
            under = self.list_rows(w[1], w)
            if deep:
                under = self.through(w[1], under, deep)
        self.opened.append(dict(page=page, row=item, shows=self.text(w), rows=under))
        for _ in range(5):
            w = self.where()
            if w[0] == MENU and w[1:] == here:
                return
            if w[0] == SHOOTING or w[2] == 1 and w[1] == page:
                break
            try:
                w = self.press('MENU')
            except WalkError as exc:                # a half press tap always closes it
                self.log(str(exc))
                break
        self.log('row %d on page %d: starting again from the shooting screen' % (item, page))
        self.close()
        self.row(page, item)

    def by_hand(self, page, item, w, seconds=170):
        """The PC may not press anything on a screen it doesn't know. Ask the person, and keep the session alive meanwhile."""
        self.log('*** Row %d on page %d opened screen %04X, which the PC cannot close. Half press the shutter button ON THE CAMERA.' % (item, page, w[0]))
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            time.sleep(1)
            if self.where()[0] in (MENU, SHOOTING):
                return
        raise WalkError('row %d on page %d is still open on the camera (screen %04X): close it there' % (item, page, w[0]))

    def through(self, page, rows, deep):
        for i, item in enumerate(rows):
            self.rows_seen.append((page, item))
            if item in self.risk:
                self.blocked.append((page, item))
            elif not self.focus(page | 1 << 8 | item << 16)[1]:
                self.log('page %d, row %d is new to this kit: not opened' % (page, item))
                self.new.append((page, item))
                self.picture(self.snap, 'new-row-%d-%d' % (page, item))
            else:
                self.log('page %d, row %d' % (page, item))
                self.visit(page, item, deep)
            if i + 1 < len(rows):
                w = self.press('DOWN')
                if w[1:] != (page, 1, rows[i + 1]):
                    raise WalkError('expected row %d on page %d, got %s' % (rows[i + 1], page, self.text(w)))
        return rows

    def all(self, tabs=None, open_rows=True, deep=False, snap=None):
        self.snap = snap
        for page in tabs or self.tabs:
            self.tab(page)
            first = self.press('RIGHT', lambda n: n[2] == 1)
            if first[1:3] != (page, 1):
                raise WalkError('no rows on page %d: %s' % (page, self.text(first)))
            rows = self.list_rows(page, first)
            self.log('tab %d: %d rows' % (page, len(rows)))
            if not open_rows:
                self.rows_seen += [(page, x) for x in rows]
                continue
            before = self.picture(snap, 'tab%d-before' % page)
            self.through(page, rows, deep)
            self.row(page, rows[0])
            after = self.picture(snap, 'tab%d-after' % page)
            if before is not None and after is not None:
                ok, score, _ = compare(after, before, self.moving(page, after.size), .0005)
                if not ok:
                    self.changed.append('tab %d looks different afterwards (%.2f%%)' % (page, score * 100))
        self.close()
        return not self.problems and not self.changed

    @staticmethod
    def moving(page, size):
        """White where the picture changes by itself: battery and Bluetooth icons, and the running clock on the Setup tab [camera]."""
        m = Image.new('L', (720, 480), 0)
        m.paste(255, (0, 0, 70, 30))
        if page == 86:
            m.paste(255, (490, 126, 720, 154))
        return m if size == m.size else m.resize(size)

    def picture(self, snap, name):
        return snap(name) if snap else None

    def summary(self):
        return dict(rows=len(self.rows_seen), opened=len(self.opened), blocked=len(self.blocked), new=len(self.new), closed_by_hand=len(self.stuck), problems=self.problems, changed=self.changed,
                    under=sum(len(o['rows']) for o in self.opened))
