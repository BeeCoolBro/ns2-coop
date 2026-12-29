"""Coos Bay Drive online: rooms of players who see each other drive, walk, race and fight.

The server never runs the game. It keeps who is in which room, passes on where
everybody is ten times a second in one bundle, and passes on events. In each room
one player is the host: their game runs the things that need one answer (the
computer players of a battle royale, the storm, who won).

Text frames, a letter and then JSON:
  from a player                              to a player
  J {n name, k world|br|duel, c code or 'NEW',    W {id, k, c, h host, k0 room state, m [[id, name, dress]..]}
     d dress, v version, u can it vote      X {why}            could not join
     (0 no, 1 page, 2 app, 3 app that is
     still fetching, 4 a file), b its build,
     e 1: the owner's early copy}
  S [..]   where I am (numbers, short words) B {t, s [[id, state]..], g host's list}
  D {..}   my car and clothes changed        M {h, m}           who is here now
  E {..}   something happened                E {i from, e event}
  T {to, e}  the same, to one player         E ..
  N {to [ids], e}  the same, to a few: the    E ..      (W says nb 1 when the room can do this)
     traffic, up to ten times a second
  G {..} / K {..}  host only: computer players / room state (given to newcomers)
  C text   chat                              C {i, n, x}
  L 0|1    host only: closed to newcomers
  A 0|1    my tab is hidden (never host then)
                                           R [..]             the owner reset games (see Resets)
  V {n, y 1|0}  my vote, or {u}               V {s ..}           the vote on the next version (coos_release.py)
  P ..     ping                              P ..               the same back
"""
import base64
import hashlib
import json
import random
import re
import threading
import time
from collections import deque

KINDS = {'world': 16, 'br': 16, 'duel': 2}
MAX_PEERS = 96
MAX_PER_IP = 16          # eight friends on one network in a battle royale, and some more in town
CODE = 'BCDFGHJKLMNPQRSTVWXZ'
WORD = re.compile(r'^[\w#:.\-]{0,24}$')
FRAME_MAX = 8192
QUIET = 25.0


def safe(v, depth=0):
    """Only plain data goes from one player to another: numbers, short ids, lists
    and dicts of them. No sentences: those are chat, and chat is filtered."""
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v if -10 ** 13 < v < 10 ** 13 else 0
    if isinstance(v, float):
        return round(v, 3) if -1e9 < v < 1e9 else 0
    if isinstance(v, str):
        return v if WORD.match(v) else ''
    if depth < 5 and isinstance(v, list):
        return [safe(x, depth + 1) for x in v[:400]]
    if depth < 5 and isinstance(v, dict):
        return {k: safe(x, depth + 1) for k, x in list(v.items())[:60] if isinstance(k, str) and WORD.match(k)}
    return None


def fam(ver):
    """From version 7 on, copies of the game only meet copies of the same version, in the open world as well."""
    return ver if ver >= 7 else 0


def dumps(o):
    return json.dumps(o, separators=(',', ':'), ensure_ascii=False)


class Resets(object):
    """What the owner has reset. Every player's game lives in their own browser or
    app, never here, so a reset is a note: when it was, for everybody or for one
    player. A game that hears of a reset newer than the last one it obeyed wipes
    itself, whether it is online now or comes back next month. The notes are a small
    file on the vault's data branch, so they outlive the server going to sleep. A
    player is a hash of the random id in their save: nothing in it says who they are."""
    TTL = 300

    def __init__(self, gh, repo, branch, make_branch, log, path='coos-resets.json'):
        self.gh, self.url, self.branch, self.make_branch, self.log = gh, '/repos/%s/contents/%s' % (repo, path), branch, make_branch, log
        self.lock, self.wlock = threading.Lock(), threading.Lock()
        self.all, self.one, self.sha, self.at, self.ok = [0, 0], {}, None, 0.0, False

    @staticmethod
    def who(pid):
        return hashlib.sha256(('coos ' + pid).encode()).hexdigest()[:16] if isinstance(pid, str) and re.match(r'^[0-9a-f]{12}$', pid) else ''

    @staticmethod
    def pair(v):                    # [when, when the buoys went too]
        good = isinstance(v, list) and len(v) == 2 and all(type(x) is int and 0 <= x < 10 ** 11 for x in v)
        return list(v) if good else [0, 0]

    def load(self, force=False):
        with self.lock:
            if not force and self.ok and time.time() - self.at < self.TTL:
                return True
        st, js = self.gh('GET', self.url + '?ref=' + self.branch)
        doc, sha = {}, None
        if st == 200 and isinstance(js, dict) and js.get('type') == 'file':
            try:
                doc, sha = json.loads(base64.b64decode(js.get('content') or '').decode('utf-8')), js.get('sha')
            except Exception:
                self.log('!! the list of Coos Drive resets is not valid JSON')
                return False
        elif st != 404:
            return False
        one = doc.get('one') if isinstance(doc, dict) else None
        with self.lock:
            self.all = self.pair(doc.get('all') if isinstance(doc, dict) else None)
            self.one = {k: self.pair(v) for k, v in (one if isinstance(one, dict) else {}).items() if re.match(r'^[0-9a-f]{16}$', k)}
            self.sha, self.at, self.ok = sha, time.time(), True
        return True

    def news(self, who):
        """[all, all with buoys, this player, this player with buoys, now], or None if not known yet."""
        with self.lock:
            return self.all + self.one.get(who, [0, 0]) + [int(time.time())] if self.ok else None

    def order(self, who, buoys):
        """Write down a reset of one player, or of 'all'. True, or why not."""
        with self.wlock:
            for _ in range(3):
                if not self.load(True):
                    return 'github'
                with self.lock:
                    al, one, sha = list(self.all), dict(self.one), self.sha
                old = al if who == 'all' else one.pop(who, [0, 0])
                now = max(int(time.time()), old[0] + 1)
                new = [now, now if buoys else old[1]]
                if who == 'all':
                    al = new
                else:
                    one[who] = new
                    while len(one) > 3000:
                        one.pop(next(iter(one)))
                doc = json.dumps({'v': 1, 'all': al, 'one': one}, indent=1) + '\n'
                body = {'message': 'coos drive: reset ' + ('everybody' if who == 'all' else 'a player'), 'branch': self.branch,
                        'content': base64.b64encode(doc.encode()).decode('ascii')}
                if sha:
                    body['sha'] = sha
                st, js = self.gh('PUT', self.url, body)
                said = str(js.get('message', '')).lower() if isinstance(js, dict) else ''
                if st in (200, 201):
                    with self.lock:
                        self.all, self.one, self.at, self.ok = al, one, time.time(), True
                        self.sha = ((js or {}).get('content') or {}).get('sha')
                    return True
                if st in (404, 422) and 'branch' in said and self.make_branch():
                    continue
                if st == 409 or (st == 422 and 'sha' in said):
                    continue
                return 'github'
        return 'busy'


class Room(object):
    def __init__(self, kind, code=None, ver=0):
        self.kind, self.code, self.ver = kind, code, ver
        self.peers, self.host, self.locked = [], None, False
        self.g, self.k = None, None


class Peer(object):
    def __init__(self, write, ip, hangup):
        self.write, self.ip, self.hangup = write, ip, hangup
        self.id, self.name, self.dress, self.room = 0, 'Player', {}, None
        self.state, self.away, self.alive = None, False, True
        self.who = ''               # a hash of the id in their save; empty: a copy of the game from before resets
        self.can, self.built, self.early = 0, 0, False      # can it show a vote and change over; which build it is
        self.last = self.joined = time.time()
        self.tokens, self.at = 80.0, time.time()
        self.said, self.last_said = deque(maxlen=6), ''
        self.cv = threading.Condition()
        self.q, self.batch = deque(), None

    def allow(self):
        now = time.time()
        self.tokens = min(80.0, self.tokens + (now - self.at) * 45)
        self.at = now
        if self.tokens < 1:
            return False
        self.tokens -= 1
        return True

    def send(self, text):
        with self.cv:
            if len(self.q) > 300:
                self.alive = False
            else:
                self.q.append(text)
            self.cv.notify()

    def tick(self, text):           # only the newest picture matters
        with self.cv:
            self.batch = text
            self.cv.notify()

    def pump(self):
        while self.alive:
            with self.cv:
                if not self.q and self.batch is None:
                    self.cv.wait(5)
                out = list(self.q)
                self.q.clear()
                if self.batch is not None:
                    out.append(self.batch)
                    self.batch = None
            try:
                for t in out:
                    self.write(t.encode('utf-8'))
            except Exception:
                break
        self.alive = False
        self.hangup()


class Arena(object):
    def __init__(self, clean_name, clean_text, muted, log, resets=None):
        self.clean_name, self.clean_text, self.muted, self.log = clean_name, clean_text, muted, log
        self.resets, self.seen = resets, {}         # who -> [name, when they were last here], only in memory
        self.release = None                         # coos_release.Release, if the server has it
        self.lock = threading.RLock()
        self.rooms, self.next_id, self.ticker = [], 1, None

    def count(self):
        with self.lock:
            return sum(len(r.peers) for r in self.rooms)

    # -- rooms --------------------------------------------------------
    def new_code(self):
        used = {r.code for r in self.rooms}
        while True:
            c = ''.join(random.choice(CODE) for _ in range(4))
            if c not in used:
                return c

    # matches only bring together copies of the game of the same version (ver); the open world too, from version 7 on
    def find(self, kind, code, ver=0, can=0):
        ver = fam(ver) if kind == 'world' else ver
        if code:
            code = code.upper()
            if code == 'NEW':
                r = Room(kind, self.new_code(), ver)
                self.rooms.append(r)
                return r, None
            for r in self.rooms:
                if r.code == code and fam(r.ver) == fam(ver):
                    return (None, 'full') if len(r.peers) >= KINDS[r.kind] else (r, None)
            if self.release and self.release.carried(code, fam(ver) or can):     # open when the version changed: the first one back opens it again
                r = Room(kind, code, ver)
                self.rooms.append(r)
                return r, None
            return None, 'ver' if fam(ver) and any(r.code == code for r in self.rooms) else 'nocode'
        for r in self.rooms:
            if r.kind == kind and r.ver == ver and r.code is None and not r.locked and len(r.peers) < KINDS[kind]:
                return r, None
        r = Room(kind, None, ver)
        self.rooms.append(r)
        return r, None

    def pick_host(self, r):
        if r.host in r.peers and not r.host.away:
            return
        up = [p for p in r.peers if not p.away] or r.peers
        r.host = up[0] if up else None

    def roster(self, r):
        return {'h': r.host.id if r.host else 0, 'm': [[p.id, p.name, p.dress] for p in r.peers]}

    def tell(self, r):
        with self.lock:
            text, peers = 'M' + dumps(self.roster(r)), list(r.peers)
        for p in peers:
            p.send(text)

    def join(self, p, j):
        kind = j.get('k') if j.get('k') in KINDS else 'world'
        code = j.get('c') if isinstance(j.get('c'), str) else ''
        ver = j.get('v') if type(j.get('v')) is int and 0 < j.get('v') < 1000 else 0
        with self.lock:
            here = [q for r in self.rooms for q in r.peers]
            if len(here) >= MAX_PEERS or sum(q.ip == p.ip for q in here) >= MAX_PER_IP:
                return p.send('X' + dumps({'why': 'full'}))
            u, b = j.get('u'), j.get('b')
            p.can, p.built, p.early = u if type(u) is int and 0 <= u <= 4 else 0, b if type(b) is int and 0 <= b < 10 ** 11 else 0, j.get('e') == 1
            r, why = self.find(kind, code[:8], ver, p.can)
            if r is None:
                return p.send('X' + dumps({'why': why}))
            p.id = self.next_id
            self.next_id += 1
            base = self.clean_name(j.get('n')) or 'Player'
            taken, p.name, n = {q.name for q in r.peers}, base, 2
            while p.name in taken:
                p.name = '%s %d' % (base[:13], n)
                n += 1
            p.dress = safe(j.get('d')) or {}
            p.who = Resets.who(j.get('p'))
            self.note(p)
            r.peers.append(p)
            p.room, p.joined = r, time.time()
            self.pick_host(r)
            hello = self.roster(r)
            hello.update({'id': p.id, 'k': r.kind, 'c': r.code or '', 'k0': r.k, 't': int(time.time() * 1000) % 10 ** 9, 'nb': 1})
            rs = self.resets and self.resets.news(p.who)
            if rs:
                hello['rs'] = rs
            if self.release and self.release.since():
                hello['rl'] = self.release.since()
            if self.release and p.can and self.release.waiting():
                hello['nx'] = self.release.waiting()
            if self.ticker is None or not self.ticker.is_alive():
                self.ticker = threading.Thread(target=self.run, daemon=True)
                self.ticker.start()
        p.send('W' + dumps(hello))
        news = self.release and self.release.hello(p)
        if news:
            p.send('V' + dumps(news))
        self.tell(r)
        self.log('coos: %s joined a %s room (%d in it)' % (p.name, r.kind, len(r.peers)))

    def note(self, p):              # lock held
        if p.who:
            self.seen.pop(p.who, None)
            self.seen[p.who] = [p.name, time.time()]
            while len(self.seen) > 300:
                self.seen.pop(next(iter(self.seen)))

    # -- the owner's panel ---------------------------------------------
    def people(self, me=''):
        """Who is here, and who was since the server woke up. Only for the owner."""
        with self.lock:
            on = [{'who': p.who, 'n': p.name, 'k': r.kind, 'c': 1 if r.code else 0, 'me': bool(p.who and p.who == me),
                   'car': p.dress.get('car') if isinstance(p.dress.get('car'), str) else ''} for r in self.rooms for p in r.peers]
            here, now = {x['who'] for x in on}, time.time()
            off = [{'who': w, 'n': n, 'ago': int(now - t), 'me': w == me} for w, (n, t) in reversed(list(self.seen.items())) if w not in here]
        return {'on': on, 'off': off[:100]}

    def tell_reset(self, who):
        """The games that are open now hear of it at once. How many that was."""
        with self.lock:
            to = [p for r in self.rooms for p in r.peers if p.who and who in ('all', p.who)]
        for p in to:
            p.send('R' + dumps(self.resets.news(p.who)))
        return len(to)

    def every(self, text):
        """To every game that can show a vote, in all rooms."""
        with self.lock:
            to = [p for r in self.rooms for p in r.peers if p.can]
        for p in to:
            p.send(text)

    def drop(self, p):
        p.alive = False
        with p.cv:
            p.cv.notify()
        with self.lock:
            r, p.room = p.room, None
            if r is None:
                return
            if p in r.peers:
                r.peers.remove(p)
            self.note(p)
            self.pick_host(r)
            if not r.peers and r in self.rooms:
                self.rooms.remove(r)
        self.tell(r)
        self.log('coos: %s left (%d left in the room)' % (p.name, len(r.peers)))

    # -- ten times a second --------------------------------------------
    def run(self):
        quiet = 0
        while quiet < 100:
            time.sleep(0.1)
            now, out = time.time(), []
            with self.lock:
                quiet = quiet + 1 if not self.rooms else 0
                for r in self.rooms:
                    for p in r.peers:
                        if now - p.last > QUIET:
                            p.alive = False
                            p.hangup()
                    if len(r.peers) < 2:
                        continue
                    b = {'t': int(now * 1000) % 10 ** 9, 's': [[p.id, p.state] for p in r.peers if p.state is not None]}
                    if r.g is not None:
                        b['g'], r.g = r.g, None
                    out.append((list(r.peers), 'B' + dumps(b)))
            for peers, text in out:
                for p in peers:
                    p.tick(text)

    # -- what a player sends -------------------------------------------
    def take(self, p, raw):
        if len(raw) > FRAME_MAX or not raw:
            return
        p.last = time.time()
        if not p.allow():
            return
        k, body = raw[:1], raw[1:]
        if k == 'P':
            return p.send('P' + body[:24])
        r = p.room
        if k == 'C':
            return self.say(p, r, body) if r else None
        try:
            v = json.loads(body) if body else None
        except ValueError:
            return
        if k == 'J':
            return self.join(p, v) if r is None and isinstance(v, dict) else None
        if r is None:
            return
        if k == 'S' and isinstance(v, list) and len(v) <= 32:
            p.state = [x for x in safe(v) if not isinstance(x, (list, dict))]
        elif k == 'E' and isinstance(v, dict) and len(body) <= 2048:
            self.pass_on(r, p, v)
        elif k == 'T' and isinstance(v, dict) and len(body) <= 2048:
            with self.lock:
                to = [q for q in r.peers if q.id == v.get('to')]
            for q in to:
                q.send('E' + dumps({'i': p.id, 'e': safe(v.get('e'))}))
        elif k == 'N' and isinstance(v, dict) and isinstance(v.get('to'), list) and len(body) <= 6144:
            with self.lock:                 # the traffic, to those close by. Whoever cannot keep up misses a picture, not the game
                to = [q for q in r.peers if q is not p and q.id in v['to']]
            text = to and 'E' + dumps({'i': p.id, 'e': safe(v.get('e'))})
            for q in to:
                if len(q.q) < 60:
                    q.send(text)
        elif k == 'D' and isinstance(v, dict) and len(body) <= 3000:
            p.dress = safe(v)
            self.tell(r)
        elif k in 'GKL' and r.host is p:
            with self.lock:
                if k == 'G':
                    r.g = safe(v)
                elif k == 'K':
                    r.k = safe(v)
                else:
                    r.locked = bool(v)
        elif k == 'A':
            with self.lock:
                p.away, was = bool(v), r.host
                self.pick_host(r)
            if r.host is not was:
                self.tell(r)
        elif k == 'V' and isinstance(v, dict) and self.release:
            self.release.hear(p, v)

    def pass_on(self, r, p, v):
        text = 'E' + dumps({'i': p.id, 'e': safe(v)})
        with self.lock:
            peers = [q for q in r.peers if q is not p]
        for q in peers:
            q.send(text)

    def say(self, p, r, text):
        text = ' '.join(''.join(c if c.isprintable() else ' ' for c in text).split())[:140]
        now = time.time()
        if not text or not self.clean_text or self.muted(p.ip) or text == p.last_said:
            return
        if len(p.said) == 6 and now - p.said[0] < 12:
            return
        p.said.append(now)
        p.last_said = text
        out = 'C' + dumps({'i': p.id, 'n': p.name, 'x': self.clean_text(text)})
        with self.lock:
            peers = list(r.peers)
        for q in peers:
            q.send(out)
