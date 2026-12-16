"""The rules of chess, for the vault's duels (see "Chess" in server.py).

Standard library only, like the rest of the server. A Game takes moves the way
the page sends them ('e2e4', 'e7e8q') and refuses any that aren't legal, so a
player can't cheat by editing the page. Squares are 0..63, a8 = 0, h1 = 63.
"""

START = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1'
FILES = 'abcdefgh'
KNIGHT = ((1, 2), (2, 1), (2, -1), (1, -2), (-1, -2), (-2, -1), (-2, 1), (-1, 2))
KING = ((0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1))
STRAIGHT = ((0, 1), (1, 0), (0, -1), (-1, 0))
SLANT = ((1, 1), (1, -1), (-1, -1), (-1, 1))
# a king or rook leaving its square, or a rook being taken on it, ends that castling
RIGHTS = {60: 'KQ', 56: 'Q', 63: 'K', 4: 'kq', 0: 'q', 7: 'k'}


def square(s):
    return (8 - int(s[1])) * 8 + FILES.index(s[0])


def name(i):
    return FILES[i % 8] + str(8 - i // 8)


def uci(m):
    return name(m[0]) + name(m[1]) + (m[2] or '')


class Game(object):
    def __init__(self, fen=START):
        rows, turn, castle, ep, half = (fen.split() + ['0'])[:5]
        self.b = []
        for ch in rows.replace('/', ''):
            self.b += ['.'] * int(ch) if ch.isdigit() else [ch]
        self.turn = turn
        self.castle = set(castle) - {'-'}
        self.ep = None if ep == '-' else square(ep)
        self.half = int(half)
        self.seen = {self.key(): 1}

    def mine(self, p, side):
        return p != '.' and (p.isupper() == (side == 'w'))

    def attacked(self, sq, by):
        """Whether that side attacks this square."""
        b, r, c = self.b, sq // 8, sq % 8
        up = by == 'w'
        pr = r + (1 if up else -1)      # a white pawn attacks from the row below
        if 0 <= pr < 8:
            for pc in (c - 1, c + 1):
                if 0 <= pc < 8 and b[pr * 8 + pc] == ('P' if up else 'p'):
                    return True
        for steps, who in ((KNIGHT, 'N'), (KING, 'K')):
            who = who if up else who.lower()
            for dr, dc in steps:
                rr, cc = r + dr, c + dc
                if 0 <= rr < 8 and 0 <= cc < 8 and b[rr * 8 + cc] == who:
                    return True
        for steps, who in ((STRAIGHT, 'RQ'), (SLANT, 'BQ')):
            who = who if up else who.lower()
            for dr, dc in steps:
                rr, cc = r + dr, c + dc
                while 0 <= rr < 8 and 0 <= cc < 8:
                    p = b[rr * 8 + cc]
                    if p != '.':
                        if p in who:
                            return True
                        break
                    rr, cc = rr + dr, cc + dc
        return False

    def pseudo(self):
        b, side = self.b, self.turn
        white = side == 'w'
        for sq in range(64):
            p = b[sq]
            if not self.mine(p, side):
                continue
            r, c, k = sq // 8, sq % 8, p.upper()
            if k == 'P':
                d = -1 if white else 1
                last = 0 if white else 7
                tos = []
                if b[(r + d) * 8 + c] == '.':
                    tos.append((r + d) * 8 + c)
                    if r == (6 if white else 1) and b[(r + 2 * d) * 8 + c] == '.':
                        tos.append((r + 2 * d) * 8 + c)
                for cc in (c - 1, c + 1):
                    if 0 <= cc < 8:
                        t = (r + d) * 8 + cc
                        if t == self.ep or (b[t] != '.' and not self.mine(b[t], side)):
                            tos.append(t)
                for t in tos:
                    if t // 8 == last:
                        for q in 'qrbn':
                            yield sq, t, q
                    else:
                        yield sq, t, None
            elif k in 'NK':
                for dr, dc in (KNIGHT if k == 'N' else KING):
                    rr, cc = r + dr, c + dc
                    if 0 <= rr < 8 and 0 <= cc < 8 and not self.mine(b[rr * 8 + cc], side):
                        yield sq, rr * 8 + cc, None
                if k == 'K':
                    them = 'b' if white else 'w'
                    home = 60 if white else 4
                    if sq == home and not self.attacked(home, them):
                        if ('K' if white else 'k') in self.castle and b[home + 1] == b[home + 2] == '.' \
                                and not self.attacked(home + 1, them):
                            yield sq, home + 2, None
                        if ('Q' if white else 'q') in self.castle and b[home - 1] == b[home - 2] == b[home - 3] == '.' \
                                and not self.attacked(home - 1, them):
                            yield sq, home - 2, None
            else:
                for dr, dc in (STRAIGHT if k == 'R' else SLANT if k == 'B' else STRAIGHT + SLANT):
                    rr, cc = r + dr, c + dc
                    while 0 <= rr < 8 and 0 <= cc < 8:
                        t = rr * 8 + cc
                        if self.mine(b[t], side):
                            break
                        yield sq, t, None
                        if b[t] != '.':
                            break
                        rr, cc = rr + dr, cc + dc

    def _put(self, m):
        """Move the pieces, and hand back what undoes it."""
        f, t, q = m
        b = self.b
        back = [(f, b[f]), (t, b[t])]
        p = b[f]
        b[f] = '.'
        b[t] = (q.upper() if p == 'P' else q) if q else p
        if p in 'Pp' and t == self.ep and f % 8 != t % 8:
            i = f // 8 * 8 + t % 8                    # en passant: the pawn taken stands beside
            back.append((i, b[i]))
            b[i] = '.'
        if p in 'Kk' and abs(f - t) == 2:
            rf, rt = (t + 1, t - 1) if t > f else (t - 2, t + 1)
            back += [(rf, b[rf]), (rt, b[rt])]
            b[rt], b[rf] = b[rf], '.'
        return back

    def legal(self):
        side, them = self.turn, 'b' if self.turn == 'w' else 'w'
        out = []
        for m in list(self.pseudo()):
            back = self._put(m)
            if not self.attacked(self.b.index('K' if side == 'w' else 'k'), them):
                out.append(m)
            for i, p in reversed(back):
                self.b[i] = p
        return out

    def in_check(self):
        return self.attacked(self.b.index('K' if self.turn == 'w' else 'k'), 'b' if self.turn == 'w' else 'w')

    def key(self):
        # an en passant square only counts if a pawn stands ready to use it
        ep = None
        if self.ep is not None:
            r = self.ep // 8 + (1 if self.turn == 'w' else -1)
            for c in (self.ep % 8 - 1, self.ep % 8 + 1):
                if 0 <= c < 8 and self.b[r * 8 + c] == ('P' if self.turn == 'w' else 'p'):
                    ep = self.ep
        return ''.join(self.b) + self.turn + ''.join(sorted(self.castle)) + str(ep)

    def push(self, m):
        """Play a move already known to be legal."""
        f, t, q = m
        p, took = self.b[f], self.b[t] != '.'
        self._put(m)
        for i in (f, t):
            self.castle -= set(RIGHTS.get(i, ''))
        self.ep = (f + t) // 2 if p in 'Pp' and abs(f - t) == 16 else None
        self.half = 0 if took or p in 'Pp' else self.half + 1
        self.turn = 'b' if self.turn == 'w' else 'w'
        k = self.key()
        self.seen[k] = self.seen.get(k, 0) + 1

    def play(self, text):
        """Play 'e2e4' if it is legal. True if it was."""
        for m in self.legal():
            if uci(m) == text:
                self.push(m)
                return True
        return False

    def bare(self, side):
        """Whether a side has too little left to ever checkmate: a king alone, or
        with one bishop or knight."""
        left = [p for p in self.b if self.mine(p, side) and p not in 'Kk']
        return not left or (len(left) == 1 and left[0] in 'BbNn')

    def dead(self):
        """Neither side can win any more."""
        left = [(p, i) for i, p in enumerate(self.b) if p not in '.Kk']
        if not left or (len(left) == 1 and left[0][0] in 'BbNn'):
            return True
        return all(p in 'Bb' for p, i in left) and len({(i // 8 + i % 8) % 2 for p, i in left}) == 1

    def over(self):
        """(winner or None, why) if the game has ended on the board, else None."""
        if not self.legal():
            if self.in_check():
                return ('b' if self.turn == 'w' else 'w'), 'mate'
            return None, 'stalemate'
        if self.dead():
            return None, 'material'
        if self.seen.get(self.key(), 0) >= 3:
            return None, 'repetition'
        if self.half >= 100:
            return None, 'fifty'
        return None
