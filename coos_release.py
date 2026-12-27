"""Coos Drive: the next version, lying ready beside the one that is out, and the vote that sends it out.

coos-next/ holds the next version: its page and the small files that go with it. coosbay-drive/tools/stage.py
puts them there; its map files sit in coos-data/ with the others, under names nobody asks for. Until the version
is out this server says there is no such thing.

The owner's panel in the game (dev key) asks everybody who is online. If more say yes than no, or the owner sends
it anyway, "version b is out since r" is written into a small file on the vault's data branch, and from then on the
new files are handed out at the old addresses. That file outlives the server going to sleep, and a vote that a
restart broke off starts again when the players are back.

Two numbers: b is the build number inside the page (COOS_BUILT), r is the moment of the release. The owner's own
app runs builds that are newer than b before the release, so whether a game has to change over is never decided
by comparing builds: a game that is not b, and was built before r, has to.

The Windows app looks into the repository before it looks here. So ten minutes later, when the version has not been
taken back, the new files are put in their final place there as well: one commit that only points at what is already
in the repository (and names r). It says [skip render], so nobody is thrown out of their room for it.

Nothing a player sends is more than "yes" or "no" to the vote that is on, and no message says where to go: a game
only ever opens its own page again.
"""
import base64
import hashlib
import json
import os
import re
import tempfile
import threading
import time

ASK = 30.0              # seconds to say yes or no
GO = 10.0               # seconds between the result and the change
CARRY = 7200            # seconds a private room's code stays good for the first one who comes back
PER_IP = 4              # votes from one address: a family at one connection, not a crowd of windows
LAND_AFTER = 600        # seconds after which the repository follows
BACK = 3600             # seconds in which it can be taken back (a player's game then goes back to how it was before)
WAIT = ('<!DOCTYPE html><html lang="en"><meta charset="utf-8"><meta http-equiv="refresh" content="3"><title>Coos Drive</title>'
        '<style>body{margin:0;height:100vh;display:grid;place-items:center;background:#0c0e0f;color:#fff;font:600 20px/1.4 Overpass,"Arial Narrow",system-ui,sans-serif}'
        'p{background:#00663f;border-radius:12px;padding:24px 34px 20px;box-shadow:inset 0 0 0 3px #00663f,inset 0 0 0 5px #fff}</style>'
        '<p>One moment, the server is just waking up</p></html>').encode()
STAGE = 'stage.json'


class Release(object):
    def __init__(self, here, gh, repo, branch, make_branch, log, arena, token, path='coos-release.json', land=True):
        self.here, self.gh, self.repo, self.branch, self.make_branch, self.log = here, gh, repo, branch, make_branch, log
        self.url = '/repos/%s/contents/%s' % (repo, path)
        self.arena, self.token, self.may_land = arena, token, land
        self.lock, self.wlock = threading.RLock(), threading.Lock()
        self.known, self.sha = False, None
        self.out, self.at, self.codes, self.landed, self.undone = 0, 0, {}, '', 0
        self.ask, self.last, self.torn = None, None, None
        self.land_try, self.land_n, self.read_at = 0.0, 0, 0.0
        self.seen = {}                  # small files, by date: path -> [date, what was in it]
        self.made = {}                  # the list for the app and ver.json, as they are from the release on: name -> path
        self.tmp, self.born, self.heard, self.tries = None, time.time(), threading.Event(), 0

    # -- what lies ready ----------------------------------------------
    def small(self, *names):
        """A small JSON file of ours, read again only when it changed."""
        p = os.path.join(self.here, *names)
        try:
            d = os.stat(p).st_mtime_ns
        except OSError:
            return None
        was = self.seen.get(p)
        if not was or was[0] != d:
            try:
                with open(p, encoding='utf-8') as f:
                    was = [d, json.load(f)]
            except (OSError, ValueError):
                was = [d, None]
            self.seen[p] = was
        return was[1]

    def live(self, k='b'):
        v = self.small('coos-app', 'ver.json')
        return v[k] if isinstance(v, dict) and type(v.get(k)) is int else 0

    def stage(self):
        """The version that lies ready: {b, h its name, x a line about it, mb}, or None. Not "newer than the one that is
        out" but "another one": the numbers of builds say nothing about which is the bigger news. Once it is out and
        the files here are from after that (their ver.json names a release), it is not waiting any more."""
        s = self.small('coos-next', STAGE)
        if not isinstance(s, dict) or type(s.get('b')) is not int or not 0 < s['b'] < 10 ** 11 or s['b'] == self.live():
            return None
        if self.out == s['b'] and self.live('r') >= self.at:
            return None
        if not os.path.isfile(os.path.join(self.here, 'coos-next', 'coos-drive.html')):
            return None
        return {'b': s['b'], 'h': str(s.get('h') or 'A new version')[:60], 'x': str(s.get('x') or '')[:160],
                'mb': s['mb'] if isinstance(s.get('mb'), (int, float)) else 0}

    def is_out(self):
        s = self.stage()
        return s['b'] if s and self.out == s['b'] else 0

    def final(self):
        """ver.json and the app's list as they are from the release on. ver.json keeps the number of the page (b), or every
        game in the new version would think there is a newer one; r beside it is what an early copy goes by. The list's
        own number is r: newer than every list an early copy came with, so the app takes this one."""
        man, b, r = self.small('coos-next', 'manifest.json'), self.out, self.at
        if not isinstance(man, dict) or not isinstance(man.get('files'), dict) or 'coos-drive.html' not in man['files']:
            return {}
        ver = ('{"b": %d, "r": %d}\n' % (b, r)).encode()
        files = dict(man['files'])
        files['coos-app/ver.json'] = [len(ver), hashlib.sha256(ver).hexdigest()]
        return {'ver.json': ver, 'manifest.json': (json.dumps({'v': r, 'files': files}, indent=0) + '\n').encode()}

    def put_up(self):                   # those two files, on this disk, for as long as this server is awake
        made = {}
        if self.is_out():
            try:
                d = self.tmp = self.tmp or tempfile.mkdtemp(prefix='coos-out-')
                for n, body in self.final().items():
                    p = os.path.join(d, '%d-%s' % (self.at, n))
                    with open(p, 'wb') as f:
                        f.write(body)
                    made[n] = p
            except OSError as e:
                self.log('!! coos: %r' % e)
        self.made = made

    def file(self, p, app=False):
        """Which file to hand out for this one: itself, the one that stands in for it, or None: no such thing."""
        try:
            rel = os.path.relpath(p, self.here).replace(os.sep, '/')
        except ValueError:
            return p
        low = rel.lower()
        if low == 'coos-next' or low.startswith('coos-next/'):
            return None
        if not (low.startswith('coos-app/') or low == 'coos-drive.html'):
            return p
        if self.unsure():       # just woken up, perhaps by this very request: which version is out?
            self.heard.wait(8)
        b = self.is_out()
        if low.startswith('coos-app/next-'):        # the Windows app fetches it beforehand; as a page there is no such thing yet
            return p if app or b and low == 'coos-app/next-%d.html' % b else None
        if b:
            n = rel[9:] if low.startswith('coos-app/') else rel
            if n in self.made:
                return self.made[n]
            q = os.path.join(self.here, 'coos-next', *n.split('/'))
            if n != STAGE and os.path.isfile(q):
                return q
        return p

    def unsure(self):
        """Just woken up, GitHub has not said yet whether the version that lies here is out already. Better a moment's wait
        than the old page: it would open the newer game of somebody who has played the new version."""
        return not self.known and time.time() - self.born < 120 and self.small('coos-next', STAGE) is not None

    def stands_in(self, p):
        """A mark for a file that stands in for an older one, or ''. The two may carry the same date, so a browser that asks
        "changed since ...?" would be told no and keep the old page."""
        try:
            rel = os.path.relpath(p, self.here).replace(os.sep, '/')
        except ValueError:
            rel = ''
        return 'next-%d-%d' % (self.out, self.at) if self.is_out() and (rel.startswith('coos-next/') or p in self.made.values()) else ''

    # -- the small file on the data branch ------------------------------
    def load(self):
        st, js = self.gh('GET', self.url + '?ref=' + self.branch)
        doc, sha = {}, None
        if st == 200 and isinstance(js, dict) and js.get('type') == 'file':
            try:
                doc, sha = json.loads(base64.b64decode(js.get('content') or '').decode('utf-8')), js.get('sha')
            except Exception:
                self.log('!! coos-release.json is not valid JSON')
                return False
        elif st != 404:
            return False
        num = lambda v: v if type(v) is int and 0 <= v < 10 ** 11 else 0
        doc = doc if isinstance(doc, dict) else {}
        with self.lock:
            first, self.known, self.read_at = not self.known, True, time.time()
            if self.ask:                # in the middle of one: what is in memory is newer
                return True
            self.sha, self.out, self.at, self.undone = sha, num(doc.get('out')), num(doc.get('at')), num(doc.get('undone'))
            self.landed = doc.get('landed') if isinstance(doc.get('landed'), str) else ''
            c = doc.get('codes')
            self.codes = {k: 1 for k in (c if isinstance(c, list) else [])[:100] if isinstance(k, str) and re.match(r'^[A-Z]{4}$', k)}
            a = doc.get('ask')
            # a restart broke it off: it starts again when somebody is back
            if first and isinstance(a, dict) and num(a.get('n')) and time.time() - num(a.get('at')) < 900 and self.out != num(a.get('b')):
                self.torn = [num(a['n']), num(a.get('b')), 0.0]
            self.put_up()
        self.heard.set()
        if first:                       # who came in before this server knew
            self.catch_up()
        return True

    def catch_up(self):
        with self.arena.lock:
            here = [p for r in self.arena.rooms for p in r.peers if p.can]
        for p in here:
            news = self.hello(p)
            if news:
                p.send('V' + json.dumps(news, separators=(',', ':'), ensure_ascii=False))

    def write(self, message, **new):
        """Change the file. True, or why not."""
        if not self.token:
            return 'token'
        with self.wlock:
            for k in range(4):
                with self.lock:
                    doc = {'v': 1, 'out': self.out, 'at': self.at, 'landed': self.landed, 'undone': self.undone, 'codes': sorted(self.codes), 'ask': None}
                    if self.ask and self.ask['stage'] == 'ask':
                        doc['ask'] = {'n': self.ask['n'], 'b': self.ask['b'], 'at': int(self.ask['t0'])}
                    sha = self.sha
                doc.update(new)
                body = {'message': 'coos drive: ' + message, 'branch': self.branch,
                        'content': base64.b64encode((json.dumps(doc, indent=1) + '\n').encode()).decode('ascii')}
                if sha:
                    body['sha'] = sha
                st, js = self.gh('PUT', self.url, body)
                said = str(js.get('message', '')).lower() if isinstance(js, dict) else ''
                if st in (200, 201):
                    with self.lock:
                        self.sha = ((js or {}).get('content') or {}).get('sha')
                    return True
                if st in (404, 422) and 'branch' in said and self.make_branch():
                    continue
                if st == 409 or (st == 422 and 'sha' in said):      # somebody else wrote: take their number, keep our words
                    s2, j2 = self.gh('GET', self.url + '?ref=' + self.branch)
                    with self.lock:
                        self.sha = j2.get('sha') if s2 == 200 and isinstance(j2, dict) else None
                    continue
                if k < 2 and st in (0, 500, 502, 503, 504):
                    time.sleep(1)
                    continue
                break
        return 'github'

    # -- the vote -------------------------------------------------------
    def voters(self):
        """Everybody whose game can show the vote: one key per player, however many windows."""
        with self.arena.lock:
            return {p.who or '#%d' % p.id for r in self.arena.rooms for p in r.peers if p.can}

    def tally(self):                    # lock held
        v = list(self.ask['votes'].values()) if self.ask else []
        side = lambda y: [[q[2], q[1], q[3]] for q in v if q[0] is y][:60]
        return side(True), side(False), sum(1 for q in v if q[0]), sum(1 for q in v if not q[0])

    def word(self):                     # lock held: what a game is told about the vote that is on
        a = self.ask
        if a['stage'] == 'wait':
            return {'s': 'wait', 'n': a['n'], 'b': a['b'], 'h': a['h']}
        yes, no, y, n = self.tally()
        return {'s': 'ask', 'n': a['n'], 'b': a['b'], 'h': a['h'], 'x': a['x'], 'left': round(max(0.0, a['end'] - time.time()), 1),
                'of': ASK, 'all': len(self.voters() | set(a['votes'])), 'y': y, 'no': n, 'yes': yes, 'nay': no, 'again': 1 if a['again'] else 0}

    def tell(self, o=None):
        with self.lock:
            if o is None:
                if not self.ask:
                    return
                self.ask['sent'], self.ask['new'] = time.time(), False
                o = self.word()
        self.arena.every('V' + json.dumps(o, separators=(',', ':'), ensure_ascii=False))

    def ready(self, s):                 # lock held: why it cannot start right now, or ''
        return ('early' if not self.known else 'none' if not s else 'out' if self.out == s['b'] else 'on' if self.ask else 'token' if not self.token else '')

    def begin(self, again=None):
        """Ask everybody. True, or why not."""
        s = self.stage()
        with self.lock:
            why = self.ready(s)
            if why:
                return why
            now = time.time()
            self.torn, self.last = None, None
            self.ask = {'n': again or int(now), 'b': s['b'], 'h': s['h'], 'x': s['x'], 't0': now, 'end': now + ASK,
                        'votes': {}, 'again': bool(again), 'stage': 'ask', 'sent': 0.0, 'new': True}
        threading.Thread(target=self.write, args=('a vote is on',), daemon=True).start()
        self.tell()
        threading.Thread(target=self.run, daemon=True).start()
        return True

    def run(self):
        while True:
            time.sleep(0.2)
            now, everybody = time.time(), self.voters()
            with self.lock:
                a = self.ask
                if not a or a['stage'] != 'ask':
                    return
                if a['votes'] and everybody and everybody <= set(a['votes']) and a['end'] - now > 3.2:      # all of them have said something
                    a['end'], a['new'] = now + 3, True
                say, over = a['new'] and now - a['sent'] > 0.35 or now - a['sent'] > 4, now >= a['end']
            if over:
                return self.finish()
            if say:
                self.tell()

    def finish(self):
        with self.lock:
            a = self.ask
            if not a or a['stage'] != 'ask':
                return
            _, _, y, n = self.tally()
            if y > n:
                a['stage'] = 'wait'
            else:
                self.ask, self.last = None, {'res': 'no', 'y': y, 'no': n, 'at': int(time.time())}
        if y > n:
            return self.send(y, n, 'vote')
        self.log('coos: the vote said no, %d to %d' % (y, n))
        self.tell({'s': 'no', 'n': a['n'], 'y': y, 'no': n})
        self.write('the vote said no')

    def send(self, y=0, n=0, how='owner'):
        """It is out: first written down, then said. True, or why not."""
        with self.lock:
            a, b = self.ask, self.ask['b']
        self.tell()
        with self.arena.lock:
            codes = {r.code: 1 for r in self.arena.rooms if r.code}
            fast = max([p.built for r in self.arena.rooms for p in r.peers if p.early and p.built < time.time() + 900] or [0])
        old = self.small('coos-app', 'manifest.json')
        old = old.get('v') if isinstance(old, dict) and type(old.get('v')) is int else 0
        r = max(int(time.time()), b + 1, old + 1, fast + 1)     # newer than every copy that went out early, also if the clock of the computer that made it is a little fast
        done = self.write('version %d is out' % b, out=b, at=r, undone=0, codes=sorted(codes), ask=None, landed='')
        with self.lock:
            self.ask = None
            self.last = {'res': 'yes' if done is True else 'fail', 'how': how, 'y': y, 'no': n, 'at': int(time.time())}
            if done is True:
                self.out, self.at, self.codes, self.landed, self.undone, self.land_n = b, r, codes, '', 0, 0
                self.put_up()
        if done is not True:
            self.log('!! coos: could not write down that version %d is out (%s)' % (b, done))
            self.tell({'s': 'fail', 'n': a['n']})
            return done
        self.log('coos: version %d is out (%s, %d to %d)' % (b, how, y, n))
        self.tell({'s': 'go', 'n': a['n'], 'b': b, 'r': r, 'h': a['h'], 'left': GO, 'y': y, 'no': n, 'how': how})
        return True

    def anyway(self):
        """The owner sends it without asking, or over a no."""
        s = self.stage()
        with self.lock:
            why = self.ready(s)
            if why:
                return why
            now = time.time()
            self.torn = None
            self.ask = {'n': int(now), 'b': s['b'], 'h': s['h'], 'x': s['x'], 't0': now, 'end': now, 'votes': {}, 'again': False,
                        'stage': 'wait', 'sent': 0.0, 'new': False}
        return self.send()

    def stop(self):
        with self.lock:
            a = self.ask
            self.torn = None
            if not a or a['stage'] != 'ask':
                return 'off'
            self.ask, self.last = None, {'res': 'off', 'y': 0, 'no': 0, 'at': int(time.time())}
        self.tell({'s': 'off', 'n': a['n']})
        threading.Thread(target=self.write, args=('the vote was called off',), daemon=True).start()
        return True

    def back(self):
        """Take it back, as long as the repository has not followed yet."""
        with self.lock:
            b = self.is_out()
            why = 'none' if not b else 'landed' if self.landed or time.time() - self.at > BACK else 'on' if self.ask else ''
            if why:
                return why
        with self.arena.lock:
            codes = {r.code: 1 for r in self.arena.rooms if r.code}
        now = int(time.time())
        done = self.write('version %d is taken back' % b, out=0, at=now, undone=b, codes=sorted(codes))
        if done is not True:
            return done
        with self.lock:
            self.out, self.at, self.undone, self.codes, self.last = 0, now, b, codes, {'res': 'back', 'y': 0, 'no': 0, 'at': now}
            self.put_up()
        self.log('coos: version %d was taken back' % b)
        self.tell({'s': 'back', 'b': b})
        return True

    # -- what comes from a game -----------------------------------------
    def hear(self, p, v):
        if type(v.get('u')) is int and 0 <= v['u'] <= 4:       # its new files have arrived, or not yet
            p.can = v['u']
            return
        y = v.get('y')
        if type(y) is not int or y not in (0, 1):
            return
        key, look = p.who or '#%d' % p.id, p.dress.get('look') if isinstance(p.dress, dict) else None
        skin = look.get('skin') if isinstance(look, dict) else ''
        with self.lock:
            a = self.ask
            if not a or a['stage'] != 'ask' or v.get('n') != a['n'] or not p.can or p.room is None:
                return
            if key not in a['votes'] and sum(1 for q in a['votes'].values() if q[4] == p.ip) >= PER_IP:
                return
            a['votes'][key] = [y == 1, p.name, p.id, skin if isinstance(skin, str) and re.match(r'^#[0-9a-fA-F]{6}$', skin) else '', p.ip]
            a['new'] = True

    def hello(self, p):
        """What somebody who comes in has to know, or None."""
        with self.lock:
            if self.torn and p.can and not self.torn[2]:
                self.torn[2] = time.time()          # the first one is back after a restart: give the others a moment
            if self.ask:
                return self.word()
            b = self.is_out()
            if not b and self.undone and p.can and p.built == self.undone and not p.early:
                return {'s': 'back', 'b': self.undone}      # it slept through the taking back
            if b and p.can and p.built and p.built < self.at and (p.early or p.built != b):      # (an early copy made after the release has it already)
                fresh = time.time() - self.at < 180
                return {'s': 'go' if fresh else 'out', 'b': b, 'r': self.at, 'h': self.stage()['h'], 'left': 6, 'y': 0, 'no': 0, 'how': 'late'}
        return None

    def carried(self, code, may):
        """A room that was open when the version changed: the first one back opens it again. Not for a copy that is too old to
        change over: it would sit in there alone. (No lock: the rooms hold theirs.)"""
        return code in self.codes and time.time() - self.at < CARRY and (may or not self.out)

    def since(self):
        """When the version that was sent out from the panel went out: the film about it plays once, from then on."""
        return self.at if self.out else 0

    def waiting(self):
        """The number of the version that lies ready: the Windows app has its page fetched beforehand and looks whether it is there."""
        s = self.stage()
        return s['b'] if s and self.out != s['b'] else 0

    def brief(self):
        """For anybody: which version is out since when, and which one was taken back. A page asks when it finds itself older
        than what its player had already."""
        with self.lock:
            return {'known': self.known, 'out': self.is_out(), 'r': self.since(), 'undone': self.undone}

    # -- for the owner's panel ------------------------------------------
    def panel(self, me=''):
        s = self.stage()
        has = lambda p: 1 if s and p.built == s['b'] and not p.early else 0
        with self.arena.lock:
            rooms = [{'k': r.kind, 'c': 1 if r.code else 0, 'm': [{'n': p.name, 'u': p.can, 'has': has(p), 'me': 1 if p.who and p.who == me else 0} for p in r.peers]}
                     for r in self.arena.rooms]
        with self.lock:
            return {'ok': True, 'known': self.known, 'stage': s, 'live': self.live(), 'out': self.is_out(), 'at': self.at, 'landed': bool(self.landed) or bool(self.out) and time.time() - self.at > BACK,
                    'token': bool(self.token), 'last': self.last, 'vote': self.word() if self.ask else None, 'rooms': rooms, 'now': int(time.time())}

    # -- in the background ----------------------------------------------
    def start(self):
        threading.Thread(target=self.keep, daemon=True).start()

    def keep(self):
        while True:
            try:
                self.look()
            except Exception as e:
                self.log('!! coos release: %r' % e)
            time.sleep(3)

    def look(self):
        now = time.time()
        if now - self.read_at > (300 if self.known else min(60, 3 * self.tries)):
            self.tries, self.read_at = self.tries + 1, now
            self.load()
        s = self.stage()
        with self.lock:
            t = self.torn
            go = t and t[2] and now - t[2] > 6 and s and s['b'] == t[1]
        if go:
            self.log('coos: the vote a restart broke off starts again')
            self.begin(again=t[0])
        if self.may_land and self.token and self.is_out() and not self.landed and not self.ask and now - self.at > LAND_AFTER \
                and self.land_n < 5 and now - self.land_try > 120 * (1 + self.land_n):
            self.land_try, self.land_n = now, self.land_n + 1
            why = self.land()
            if why is True:
                self.log('coos: the repository has version %d in its place now' % self.out)
            else:
                self.log('!! coos: the repository could not follow (%s), try %d' % (why, self.land_n))

    # -- the repository follows -------------------------------------------
    def land(self):
        """One commit on the default branch: the page and the app's small files point at what lies in coos-next/."""
        b, R = self.is_out(), '/repos/%s' % self.repo
        name = self.stage()['h'] if b else ''
        own = self.final() if b else {}
        if not own:
            return 'no list'
        for _ in range(3):
            st, repo = self.gh('GET', R)
            main = repo.get('default_branch') if st == 200 and isinstance(repo, dict) else None
            if not main or not re.match(r'^[\w.\-/]{1,60}$', main):
                return 'repo'
            st, ref = self.gh('GET', '%s/git/ref/heads/%s' % (R, main))
            top = ref['object']['sha'] if st == 200 and isinstance(ref, dict) else None
            st, com = self.gh('GET', '%s/git/commits/%s' % (R, top)) if top else (0, None)
            if st != 200:
                return 'commit'
            tree = com['tree']['sha']
            names = self.folder(R, tree)
            nxt = self.folder(R, names['coos-next'][1]) if names and names.get('coos-next', ('',))[0] == 'tree' else None
            if not nxt or STAGE not in nxt or 'coos-drive.html' not in nxt:
                return 'nothing lies ready in the repository'
            st, blob = self.gh('GET', '%s/git/blobs/%s' % (R, nxt[STAGE][1]))
            try:
                there = json.loads(base64.b64decode(blob['content']).decode('utf-8'))['b']
            except Exception:
                there = 0
            if there != b:
                return 'the repository has another version ready'
            put = {n if n == 'coos-drive.html' else 'coos-app/' + n: sha for n, (kind, sha) in nxt.items() if kind == 'blob' and n != STAGE}
            for n, body in own.items():         # the two that name the moment of the release
                st, js = self.gh('POST', R + '/git/blobs', {'content': base64.b64encode(body).decode('ascii'), 'encoding': 'base64'})
                if st != 201:
                    return 'blob %s' % st
                put['coos-app/' + n] = js['sha']
            st, new = self.gh('POST', R + '/git/trees', {'base_tree': tree, 'tree': [{'path': p, 'mode': '100644', 'type': 'blob', 'sha': s} for p, s in sorted(put.items())]})
            if st != 201:
                return 'tree %s' % st
            st, com = self.gh('POST', R + '/git/commits', {'message': 'Coos Drive: %s is out [skip render]\n\nVoted for by the players, sent out from the owner\'s panel. '
                                                                      'Only points at the files that were lying ready in coos-next/.' % name, 'tree': new['sha'], 'parents': [top]})
            if st != 201:
                return 'commit %s' % st
            if self.is_out() != b:
                return 'taken back'
            st, _ = self.gh('PATCH', '%s/git/refs/heads/%s' % (R, main), {'sha': com['sha'], 'force': False})
            if st == 200:
                with self.lock:
                    self.landed = com['sha']
                self.write('the repository has version %d' % b)
                return True
            if st not in (409, 422):
                return 'ref %s' % st
            time.sleep(1)               # somebody pushed in between: from the top
        return 'busy'

    def folder(self, R, sha):
        st, t = self.gh('GET', '%s/git/trees/%s' % (R, sha))
        if st != 200 or not isinstance(t, dict):
            return None
        return {e['path']: (e['type'], e['sha']) for e in t.get('tree', []) if isinstance(e, dict)}
