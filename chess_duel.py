"""Chess duels for the vault: who plays whom, and the clocks.

The server is the referee. It holds every game, checks every move with
chess_rules.py, and runs both clocks, so a changed page can't win by cheating
the rules or the time. server.py hands each /ws-chess socket to one Arena and
gives it the few things it needs from there (how to send, the chat filter, the
owner's mutes). Nothing is kept once a game is over: no ratings, no board.

Messages are small JSON objects with a "t". From a page:
  hi {n, g, k, key, v}      who I am (g, k: a game to rejoin; key: the owner's, for the owner's name; v: my id in the vault's chat)
  seek {tc} / unseek        wait for anyone            take {id}  play that waiting person
  room {code, tc}           a private duel, two people with the same code
  ask {to, tc} / ans {rid, ok}                         challenge someone on the chess page
  mv {m, i} resign draw nodraw again leave say {text}  in a game
  watch {g} / unwatch       see a game being played
"""
import collections
import os
import re
import threading
import time

import chess_rules

TIMES = {'1': (60, 0), '3': (180, 2), '5': (300, 0), '10': (600, 0), '0': (0, 0)}   # minutes: (seconds, added per move)
VAULT_ID = re.compile(r'[0-9a-f]{10}')
CODE = re.compile(r'[0-9a-z]{6,24}')
MOVE = re.compile(r'[a-h][1-8][a-h][1-8][qrbn]?')
FIRST_MOVE = 40             # seconds for each side's first move, or the game is called off
FIRST_MOVE_NO_CLOCK = 180
AWAY = 45                   # seconds to come back after losing the connection
AWAY_NO_CLOCK = 120
LAG = 0.12                  # seconds of every move forgiven, for the trip to the server
QUIET = 40                  # seconds of silence (pages ping every 12) before a socket is dropped
PEERS_MAX = 300
PER_IP = 40                 # a school shares one address
KEEP_OVER = 600             # seconds a finished game is kept, for a rematch or a refresh
ASK_TTL = 30


def other(c):
    return 'b' if c == 'w' else 'w'


class Peer(object):
    def __init__(self, write, ip, hangup):
        self.write, self.ip, self.hangup = write, ip, hangup
        self.id = os.urandom(5).hex()
        self.name = 'Player'
        self.vault = None           # their id in the vault's chat, when chess is open inside it
        self.game = self.side = None
        self.watching = None
        self.seek = None            # the time control waited for
        self.since = 0.0
        self.code = None            # the private duel waited in
        self.code_tc = '5'
        self.alive = True
        self.last = time.time()
        self.tokens, self.refilled = 30.0, time.time()
        self.q = collections.deque()
        self.lock = threading.Lock()

    def allow(self, cost=1.0):
        now = time.time()
        self.tokens = min(30.0, self.tokens + (now - self.refilled) * 4)
        self.refilled = now
        if self.tokens < cost:
            return False
        self.tokens -= cost
        return True

    def flush(self):
        # what was queued goes out in the order it was queued
        with self.lock:
            while self.q:
                obj = self.q.popleft()
                if not self.alive:
                    continue
                try:
                    self.write(obj)
                except Exception:
                    self.alive = False


class Game(object):
    def __init__(self, white, black, tc):
        self.id = os.urandom(5).hex()
        self.pos = chess_rules.Game()
        self.moves = []
        self.took = []              # tenths of a second each move took
        self.tc = tc
        self.base, self.inc = TIMES[tc]
        self.clk = {'w': float(self.base), 'b': float(self.base)}
        self.turn_at = time.monotonic()
        self.peer = {'w': white, 'b': black}
        self.name = {'w': white.name, 'b': black.name}
        self.key = {'w': os.urandom(12).hex(), 'b': os.urandom(12).hex()}
        self.gone = {'w': None, 'b': None}
        self.end = None
        self.ended_at = 0.0
        self.offer = None
        self.offered = {'w': -99, 'b': -99}   # ply of each side's last draw offer
        self.again = set()
        self.watchers = set()
        self.chat = []

    def running(self):
        return self.end is None and self.base > 0 and len(self.moves) >= 2

    def clocks(self):
        c = dict(self.clk)
        if self.running():
            t = self.pos.turn
            c[t] = max(0.0, c[t] - (time.monotonic() - self.turn_at))
        return [int(c['w'] * 1000), int(c['b'] * 1000)]

    def first_limit(self):
        return FIRST_MOVE if self.base else FIRST_MOVE_NO_CLOCK


class Arena(object):
    def __init__(self, clean_name, clean_text, muted, log, tell_vault):
        self.clean_name, self.clean_text, self.muted = clean_name, clean_text, muted
        self.log, self.tell_vault = log, tell_vault
        self.lock = threading.RLock()
        self.peers = set()
        self.games = {}
        self.asks = {}              # rid -> {'frm', 'to', 'tc', 'at'}
        self.used = collections.deque(maxlen=400)   # private codes already played
        self.lobby_due = True
        self.vault_was = None
        self.touched = set()

    # ── sending ──
    def put(self, peer, obj):
        if peer is not None and peer.alive:
            peer.q.append(obj)
            self.touched.add(peer)

    def flush(self):
        """Send what the last step queued. Never call with the lock held."""
        with self.lock:
            peers, self.touched = self.touched, set()
        for p in peers:
            p.flush()

    def both(self, g, obj, watchers=True):
        for c in 'wb':
            self.put(g.peer[c], obj)
        if watchers:
            for p in g.watchers:
                self.put(p, obj)

    # ── the lobby ──
    def lobby(self):
        seeks = sorted((p for p in self.peers if p.seek), key=lambda p: p.since)
        live = [g for g in self.games.values() if g.end is None]
        return {'t': 'lobby',
                'seeks': [{'id': p.id, 'n': p.name, 'tc': p.seek} for p in seeks[:20]],
                'games': [{'g': g.id, 'w': g.name['w'], 'b': g.name['b'],
                           'tc': g.tc, 'i': len(g.moves)} for g in live[:30]],
                'people': [{'id': p.id, 'n': p.name, 'v': p.vault, 'on': bool(p.game and p.game.end is None)}
                           for p in sorted(self.peers, key=lambda p: p.name.lower())[:80]]}

    def brief(self):
        """What the vault's Chat tab shows on its Chess button."""
        with self.lock:
            wait = sorted((p for p in self.peers if p.seek), key=lambda p: p.since)
            return {'t': 'chess', 'wait': [{'n': p.name, 'tc': p.seek} for p in wait[:5]], 'n': len(wait),
                    'live': sum(1 for g in self.games.values() if g.end is None)}

    # ── games ──
    def view(self, g, side=None):
        out = {'t': 'game', 'g': g.id, 'tc': g.tc, 'n': [g.name['w'], g.name['b']],
               'm': list(g.moves), 's': list(g.took), 'clk': g.clocks(), 'run': g.running(), 'end': g.end,
               'here': [g.gone['w'] is None, g.gone['b'] is None]}
        if g.end is None and len(g.moves) < 2:
            out['first'] = max(0, round(g.first_limit() - (time.monotonic() - g.turn_at)))
        if side:
            out.update(you=side, k=g.key[side], chat=list(g.chat), offer=g.offer, again=sorted(g.again))
        return out

    def start(self, a, b, tc, keep=False):
        """Begin a game. Who is White is a coin toss, unless a keeps it."""
        for p in (a, b):
            self.leave(p)
            p.seek = p.code = None
            self.unwatch(p)
        if not keep and os.urandom(1)[0] & 1:
            a, b = b, a
        g = Game(a, b, tc)
        for c in 'wb':
            g.peer[c].game, g.peer[c].side = g, c
        self.games[g.id] = g
        for c in 'wb':
            self.put(g.peer[c], self.view(g, c))
        self.lobby_due = True
        self.log('chess: %s vs %s (%s)' % (g.name['w'], g.name['b'], tc))

    def finish(self, g, winner, why):
        if g.end is not None:
            return
        clk = g.clocks()
        g.clk = {'w': clk[0] / 1000.0, 'b': clk[1] / 1000.0}
        g.end = {'win': winner, 'why': why}
        g.ended_at = time.monotonic()
        g.offer = None
        self.both(g, {'t': 'end', 'g': g.id, 'end': g.end, 'clk': clk})
        self.lobby_due = True
        self.log('chess: %s vs %s ended: %s (%s)' % (g.name['w'], g.name['b'], winner or 'nobody', why))

    def give_up(self, g, side, why='resigned'):
        """A side stops playing: a loss, or nothing at all before both have moved."""
        if len(g.moves) < 2:
            self.finish(g, None, 'aborted')
        else:
            self.finish(g, other(side), why)

    def move(self, p, msg):
        g, text, i = p.game, msg.get('m'), msg.get('i')
        ok = g.end is None and g.pos.turn == p.side and i == len(g.moves) and isinstance(text, str) and MOVE.fullmatch(text)
        if ok and self.flagged(g):
            return
        if not ok or not g.pos.play(text):
            self.put(p, self.view(g, p.side))        # put the page right
            return
        now = time.monotonic()
        if len(g.moves) >= 2 and g.base:
            g.clk[p.side] = max(0.05, g.clk[p.side] - max(0.0, now - g.turn_at - LAG)) + g.inc
        g.took.append(int((now - g.turn_at) * 10))
        g.turn_at = now
        g.moves.append(text)
        if g.offer == other(p.side):
            g.offer = None                           # playing on says no to the draw
        self.both(g, {'t': 'mv', 'g': g.id, 'm': text, 'i': len(g.moves), 's': g.took[-1], 'clk': g.clocks(), 'run': g.running()})
        over = g.pos.over()
        if over:
            self.finish(g, *over)

    def flagged(self, g):
        """End a game whose clock has run out. True if it did."""
        if not g.running():
            return False
        side = g.pos.turn
        if g.clk[side] - (time.monotonic() - g.turn_at) > 0:
            return False
        bare = g.pos.bare(other(side))
        self.finish(g, None if bare else other(side), 'timeout-draw' if bare else 'time')
        return True

    def leave(self, p):
        """Walk away from a game: gives it up if it is still going."""
        g, side = p.game, p.side
        p.game = p.side = None
        if g is None or g.peer[side] is not p:
            return
        g.peer[side] = None
        if g.end is None:
            self.give_up(g, side)
        self.put(g.peer[other(side)], {'t': 'left', 'g': g.id})

    def unwatch(self, p):
        if p.watching is not None:
            p.watching.watchers.discard(p)
            p.watching = None

    # ── one message from a page ──
    def hear(self, p, msg):
        t = msg.get('t')
        p.last = time.time()
        if t == 'ping':
            self.put(p, {'t': 'pong'})
            return
        if not p.allow(4.0 if t in ('say', 'seek', 'ask', 'room') else 1.0):
            self.put(p, {'t': 'err', 'msg': 'Slow down a little.'})
            if t == 'mv' and p.game:
                self.put(p, self.view(p.game, p.side))
            return
        g, tc = p.game, msg.get('tc')
        tc = tc if isinstance(tc, str) and tc in TIMES else '5'
        live = g is not None and g.end is None
        if t == 'hi':
            self.hello(p, msg)
        elif t == 'seek' and not live:
            self.leave(p)
            self.unwatch(p)
            p.code = None
            mate = min((o for o in self.peers if o is not p and o.seek == tc),
                       key=lambda o: o.since, default=None)
            if mate:
                self.start(mate, p, tc)
            else:
                p.seek, p.since = tc, time.time()
                self.put(p, {'t': 'seeking', 'tc': tc})
                self.lobby_due = True
        elif t == 'unseek':
            p.seek = p.code = None
            self.lobby_due = True
        elif t == 'take' and not live:
            mate = next((o for o in self.peers if o.id == msg.get('id') and o.seek and o is not p), None)
            if mate:
                self.start(mate, p, mate.seek)
            else:
                self.put(p, {'t': 'err', 'msg': 'Someone got there first.'})
        elif t == 'room' and not live and CODE.fullmatch(str(msg.get('code') or '')):
            self.room(p, msg['code'], tc)
        elif t == 'ask' and not live:
            to = next((o for o in self.peers if o.id == msg.get('to') and o is not p), None)
            if to is None or (to.game and to.game.end is None):
                self.put(p, {'t': 'err', 'msg': 'They can\'t play right now.'})
            elif not any(a['frm'] is p and a['to'] is to for a in self.asks.values()):
                rid = os.urandom(5).hex()
                self.asks[rid] = {'frm': p, 'to': to, 'tc': tc, 'at': time.time()}
                self.put(to, {'t': 'ask', 'rid': rid, 'n': p.name, 'tc': tc})
                self.put(p, {'t': 'asked', 'n': to.name})
        elif t == 'ans':
            a = self.asks.get(str(msg.get('rid')))
            if a and a['to'] is p:
                del self.asks[msg['rid']]
                frm = a['frm']
                if msg.get('ok') is not True:
                    self.put(frm, {'t': 'err', 'msg': p.name + ' said no thanks.'})
                elif live or not frm.alive or (frm.game and frm.game.end is None):
                    self.put(p, {'t': 'err', 'msg': 'They can\'t play any more.'})
                else:
                    self.start(frm, p, a['tc'])
        elif t == 'watch':
            w = self.games.get(str(msg.get('g')))
            if w and not live and w is not g:
                self.leave(p)
                self.unwatch(p)
                p.seek = p.code = None
                p.watching = w
                w.watchers.add(p)
                self.put(p, self.view(w))
                self.lobby_due = True
            elif not w:
                self.put(p, {'t': 'err', 'msg': 'That game has ended.'})
        elif t == 'unwatch':
            self.unwatch(p)
        elif g is None:
            return
        elif t == 'mv':
            self.move(p, msg)
        elif t == 'resign' and live:
            self.give_up(g, p.side)
        elif t == 'draw' and live and len(g.moves) >= 2:
            if g.offer == other(p.side):
                self.finish(g, None, 'agreed')
            elif g.offer is None and len(g.moves) - g.offered[p.side] >= 10:
                g.offer, g.offered[p.side] = p.side, len(g.moves)
                self.both(g, {'t': 'draw', 'g': g.id, 'by': p.side}, False)
            elif g.offer is None:
                self.put(p, {'t': 'err', 'msg': 'You just offered a draw. Play a few moves first.'})
        elif t == 'nodraw' and live and g.offer == other(p.side):
            g.offer = None
            self.both(g, {'t': 'nodraw', 'g': g.id}, False)
        elif t == 'again' and not live:
            mate = g.peer[other(p.side)]
            if mate is None:
                self.put(p, {'t': 'left', 'g': g.id})
                return
            g.again.add(p.side)
            if len(g.again) == 2:
                self.start(g.peer['b'], g.peer['w'], g.tc, keep=True)     # colours swap for the rematch
            else:
                self.both(g, {'t': 'again', 'g': g.id, 'by': p.side}, False)
        elif t == 'leave':
            self.leave(p)
        elif t == 'say':
            self.say(p, g, msg)

    def hello(self, p, msg):
        p.name = self.clean_name(msg.get('n'), msg.get('key')) or 'Player'
        p.vault = msg['v'] if VAULT_ID.fullmatch(str(msg.get('v') or '')) else None
        self.put(p, {'t': 'you', 'id': p.id, 'n': p.name})
        self.put(p, self.lobby())
        self.lobby_due = True
        if not msg.get('g') or p.game is not None:
            return
        g = self.games.get(str(msg['g']))
        side = next((c for c in 'wb' if msg.get('k') == g.key[c]), None) if g else None
        if side is None:
            self.put(p, {'t': 'nogame'})
            return
        old = g.peer[side]
        if old is not None:                          # the same seat, opened again: the new page has it
            old.game = old.side = None
            self.put(old, {'t': 'moved'})
        g.peer[side], g.gone[side] = p, None
        p.game, p.side = g, side
        self.put(p, self.view(g, side))
        self.both(g, {'t': 'here', 'g': g.id, 'side': side, 'on': True})

    def room(self, p, code, tc):
        if code in self.used:
            self.put(p, {'t': 'err', 'code': 'room', 'msg': 'That duel has already been played.'})
            return
        self.leave(p)
        self.unwatch(p)
        p.seek = None
        mate = next((o for o in self.peers if o.code == code and o is not p), None)
        if mate:
            self.used.append(code)
            self.start(mate, p, mate.code_tc)
        else:
            p.code, p.code_tc = code, tc
            self.put(p, {'t': 'room', 'code': code, 'tc': tc})

    def say(self, p, g, msg):
        text = ' '.join(str(msg.get('text') or '').split())[:160]
        if not text or len(g.chat) >= 400:
            return
        if self.clean_text is None:
            self.put(p, {'t': 'err', 'msg': 'Chat is offline.'})
            return
        if self.muted(p.ip) > 0:
            self.put(p, {'t': 'err', 'msg': 'You are muted, so you can\'t chat right now.'})
            return
        line = [p.side, self.clean_text(text)]
        g.chat.append(line)
        self.both(g, {'t': 'say', 'g': g.id, 'm': line}, False)

    # ── sockets coming and going ──
    def join(self, p):
        with self.lock:
            ok = len(self.peers) < PEERS_MAX and sum(1 for o in self.peers if o.ip == p.ip) < PER_IP
            if ok:
                self.peers.add(p)
            else:
                self.put(p, {'t': 'err', 'code': 'busy', 'msg': 'Too many chess boards open from here.'})
        self.flush()
        return ok

    def take_in(self, p, msg):
        with self.lock:
            self.hear(p, msg)
        self.flush()

    def drop(self, p):
        with self.lock:
            p.alive = False
            self.peers.discard(p)
            self.unwatch(p)
            g, side = p.game, p.side
            p.game = None
            if g is not None and g.peer[side] is p:
                g.peer[side] = None
                if g.end is None:
                    g.gone[side] = time.monotonic()
                    self.both(g, {'t': 'here', 'g': g.id, 'side': side, 'on': False,
                                  's': AWAY if g.base else AWAY_NO_CLOCK})
                else:
                    self.both(g, {'t': 'left', 'g': g.id}, False)
            self.lobby_due = True
        self.flush()

    # ── twice a second: clocks, people who went quiet, the lobby ──
    def tick(self):
        now, wall = time.monotonic(), time.time()
        with self.lock:
            for g in list(self.games.values()):
                if g.end is not None:
                    if now - g.ended_at > KEEP_OVER:
                        for c in 'wb':
                            if g.peer[c] is not None:
                                g.peer[c].game = g.peer[c].side = None
                        for w in list(g.watchers):
                            self.unwatch(w)
                        del self.games[g.id]
                    continue
                if self.flagged(g):
                    continue
                if len(g.moves) < 2 and now - g.turn_at > g.first_limit():
                    self.finish(g, None, 'aborted')
                    continue
                for c in 'wb':
                    if g.gone[c] and now - g.gone[c] > (AWAY if g.base else AWAY_NO_CLOCK):
                        self.give_up(g, c, 'left')
                        break
            for rid in [r for r, a in self.asks.items() if wall - a['at'] > ASK_TTL]:
                a = self.asks.pop(rid)
                self.put(a['frm'], {'t': 'err', 'msg': a['to'].name + ' didn\'t answer.'})
                self.put(a['to'], {'t': 'unask', 'rid': rid})
            quiet = [p for p in self.peers if wall - p.last > QUIET]
            if self.lobby_due:
                self.lobby_due = False
                lob = self.lobby()
                for p in self.peers:
                    self.put(p, lob)
        self.flush()
        for p in quiet:
            p.hangup()
        brief = self.brief()
        if brief != self.vault_was:
            self.vault_was = brief
            self.tell_vault(brief)

    def loop(self):
        cried = 0.0
        while True:
            try:
                self.tick()
            except Exception as e:          # pragma: no cover
                if time.time() - cried > 60:
                    cried = time.time()
                    self.log('!! chess loop: %r' % e)
            time.sleep(0.5)
