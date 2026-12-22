/* BeeSide chat, on every page of the site.
   The same room as the Chat tab in Bee's Vault, over the same websocket
   (/chat on this server). A small button sits in the corner of the front page
   and over every place opened from it; it opens a panel with the room in it.
   Inside the vault it steps aside, because the vault has the room already, and
   it hangs up so nobody is counted twice. It connects only once someone opens
   it, then stays connected for the rest of the visit so it can count what
   arrives while the panel is shut. The server filters every name and message;
   here text only ever reaches the page through textContent.
   The front page's Shell tells it where you are (BSChat.setPlace). Loaded on a
   page of its own (a game visited directly) it works the place out from the
   address. It does nothing inside a frame, except on the front page inside
   BeeSide Onlined (index.html's head says which that is). */
(function () {
  'use strict';
  if ((window.top !== window && !window.BS_ONLINED) || window.BSChat) return;
  var D = document;
  var HOME = 'https://ns2-coop.onrender.com', HOME_WS = 'wss://ns2-coop.onrender.com/chat';
  var PATHS = { vault: '/vault', 'neon-siege': '/neon-siege', projects: '/projects', rotfall: '/rotfall', 'rotfall-2': '/rotfall-2',
                'bounce-brawl': '/bounce-brawl', 'scrapyard-skirmish': '/scrapyard-skirmish', 'coos-drive': '/coos-drive' };
  // what the vault's people list shows you playing
  var GAMES = { 'neon-siege': 'NEON SIEGE 2', rotfall: 'ROTFALL', 'rotfall-2': 'ROTFALL 2',
                'bounce-brawl': 'Bounce Brawl 2', 'scrapyard-skirmish': 'Scrapyard Skirmish', 'coos-drive': 'Coos Drive' };
  var web = /^https?:$/.test(location.protocol);
  var S = { ws: null, url: null, connected: false, want: false, busy: false, retry: 0, retryT: null, pingT: null,
            msgs: [], online: 0, unread: 0, pinged: false, mine: {}, me: '', place: '', open: false, noteT: null, renameT: null };

  function store(k, v) {
    try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) {}
    return null;
  }
  function myName() { return String(store('player-name') || '').trim().slice(0, 20) || 'Guest'; }
  function ownerKey() { return store('devmode-unlocked') === '1' ? store('linksOwnerKey') || '' : ''; }
  function skipper() { return store('tour-skipped') === '1'; }
  function keyOf(path) {
    path = String(path || '').replace(/\/+$/, '');
    for (var k in PATHS) if (PATHS[k] === path) return k;
    return '';
  }

  // ── the look ─────────────────────────────────────────────────────
  var css = '' +
    '.bc{--bc-bg:#12110f;--bc-card:#1a1816;--bc-raised:#24211e;--bc-line:rgba(239,233,222,.08);--bc-line2:rgba(239,233,222,.14);' +
    '--bc-text:#efe9de;--bc-text2:#aaa398;--bc-muted:#8a847a;--bc-honey:#ffd633;--bc-live:#4cc38a;--bc-bad:#e3a397;' +
    "--bc-sans:'Space Grotesk',system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;--bc-mono:'JetBrains Mono',ui-monospace,'Cascadia Mono',Consolas,monospace;" +
    'font:400 14px/1.45 var(--bc-sans);color:var(--bc-text);-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale}' +
    '.bc[hidden],.bc [hidden]{display:none!important}' +
    '.bc *,.bc *::before,.bc *::after{box-sizing:border-box}' +
    '.bc :where(button){font:inherit;color:inherit;-webkit-tap-highlight-color:transparent}' +
    '.bc :focus-visible{outline:2px solid var(--bc-honey);outline-offset:2px}' +
    '.bc svg{display:block;flex:none}' +
    // the button in the corner
    '.bc-launch{position:fixed;right:20px;bottom:20px;z-index:75;display:flex;align-items:center;gap:8px;height:44px;padding:0 16px 0 14px;' +
    'border:1px solid var(--bc-line2);border-radius:12px;background:var(--bc-card);font-size:14px;font-weight:500;cursor:pointer;' +
    'box-shadow:0 8px 24px rgba(0,0,0,.35);transition:background-color .15s,opacity .2s,transform .15s cubic-bezier(.22,1,.36,1);' +
    'animation:bc-in .4s cubic-bezier(.22,1,.36,1) 1.2s backwards}' +
    '.bc-launch:hover{background:var(--bc-raised)}' +
    '.bc-launch:active{transform:translateY(1px)}' +
    '.bc-launch svg{width:18px;height:18px;color:var(--bc-text2)}' +
    '.bc-launch[aria-expanded="true"]{background:var(--bc-raised)}' +
    '.bc-count{display:flex;align-items:center;gap:6px;margin-left:4px;font:400 12px/1 var(--bc-mono);color:var(--bc-muted)}' +
    '.bc-count i{width:6px;height:6px;border-radius:50%;background:var(--bc-live)}' +
    '.bc-badge{position:absolute;top:-6px;right:-6px;min-width:18px;height:18px;padding:0 5px;border-radius:9px;background:var(--bc-text);' +
    'color:#12110f;font:500 11px/18px var(--bc-mono);text-align:center}' +
    '.bc-badge.ping{background:var(--bc-honey)}' +
    // over a place it is a small tab on the middle of the right edge: games
    // keep their minimaps, wave buttons and abilities in the corners
    '.bc.in-place .bc-launch{top:50%;right:0;bottom:auto;width:36px;height:48px;margin-top:-24px;padding:0;justify-content:center;' +
    'border-right:0;border-radius:10px 0 0 10px;box-shadow:0 4px 16px rgba(0,0,0,.35);opacity:.75;animation:none}' +
    '.bc.in-place .bc-launch:active{transform:none}' +
    '.bc.in-place .bc-launch:hover,.bc.in-place .bc-launch:focus-visible,.bc.in-place .bc-launch[aria-expanded="true"]{opacity:1}' +
    '.bc.in-place .bc-word,.bc.in-place .bc-count{display:none}' +
    '.bc.in-place .bc-badge{right:auto;left:-6px}' +
    '.bc.in-place .bc-panel{top:max(16px,calc(50% - 280px));right:48px;bottom:max(16px,calc(50% - 280px));height:auto;transform-origin:100% 50%}' +
    // the panel
    '.bc-panel{position:fixed;right:20px;bottom:76px;z-index:76;display:flex;flex-direction:column;width:360px;height:min(560px,calc(100vh - 112px));' +
    'background:var(--bc-card);border:1px solid var(--bc-line2);border-radius:16px;box-shadow:0 24px 64px rgba(0,0,0,.5);overflow:hidden;' +
    'transform-origin:100% 100%;animation:bc-pop .18s cubic-bezier(.22,1,.36,1)}' +
    '.bc-head{display:flex;align-items:center;gap:12px;flex:none;height:56px;padding:0 8px 0 16px;border-bottom:1px solid var(--bc-line)}' +
    '.bc-title{font-size:15px;font-weight:500}' +
    '.bc-state{display:flex;align-items:center;gap:6px;font:400 12px/1 var(--bc-mono);color:var(--bc-muted)}' +
    '.bc-state i{width:6px;height:6px;border-radius:50%;background:var(--bc-muted)}' +
    '.bc-state.on i{background:var(--bc-live)}' +
    '.bc-x{display:grid;place-items:center;width:36px;height:36px;margin-left:auto;border:0;border-radius:8px;background:none;color:var(--bc-text2);cursor:pointer}' +
    '.bc-x:hover{background:var(--bc-raised);color:var(--bc-text)}' +
    '.bc-x svg{width:18px;height:18px}' +
    '.bc-body{position:relative;flex:1;min-height:0;display:flex;flex-direction:column}' +
    '.bc-list{flex:1;min-height:0;overflow-y:auto;padding:12px 16px 12px;overscroll-behavior:contain;scrollbar-width:thin;scrollbar-color:rgba(239,233,222,.14) transparent}' +
    '.bc-room{margin:0 0 4px;font-size:12px;color:var(--bc-muted)}' +
    '.bc-empty{margin:24px 0 0;font-size:13px;color:var(--bc-muted);text-align:center}' +
    '.bc-day{display:flex;align-items:center;gap:8px;margin:16px 0 0;font-size:11px;color:var(--bc-muted)}' +
    '.bc-day::before,.bc-day::after{content:"";flex:1;height:1px;background:var(--bc-line)}' +
    '.bc-msg{margin-top:12px}' +
    '.bc-msg.cont{margin-top:2px}' +
    '.bc-msg.pinged{margin-left:-16px;margin-right:-16px;padding:2px 16px 2px 14px;border-left:2px solid var(--bc-honey);background:rgba(255,214,51,.05)}' +
    '.bc-msg.fresh{animation:bc-fresh .22s cubic-bezier(.22,1,.36,1)}' +
    '.bc-meta{display:flex;align-items:center;gap:6px;min-width:0;margin-bottom:2px}' +
    '.bc-name{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:13px;font-weight:500}' +
    '.bc-msg.owner .bc-name{color:var(--bc-honey)}' +
    '.bc-you{font-size:12px;color:var(--bc-muted)}' +
    '.bc-time{flex:none;margin-left:auto;font:400 11px/1 var(--bc-mono);color:var(--bc-muted)}' +
    '.bc-tag{display:inline-flex;align-items:center;gap:4px;flex:none;height:18px;padding:0 6px;border:1px solid var(--bc-line2);border-radius:4px;' +
    'font-size:11px;line-height:1;color:var(--bc-text2);white-space:nowrap}' +
    '.bc-tag svg{width:11px;height:11px;fill:currentColor}' +
    '.bc-tag.owner{color:var(--bc-honey);border-color:rgba(255,214,51,.3)}' +
    '.bc-text{overflow-wrap:anywhere;white-space:pre-wrap}' +
    '.bc-at{color:var(--bc-honey)}' +
    '.bc-at.me{padding:0 2px;border-radius:4px;background:rgba(255,214,51,.12)}' +
    '.bc-new{position:absolute;left:50%;bottom:8px;display:flex;align-items:center;gap:6px;height:28px;padding:0 12px;transform:translateX(-50%);' +
    'border:1px solid var(--bc-line2);border-radius:8px;background:var(--bc-raised);font-size:12px;cursor:pointer;box-shadow:0 4px 12px rgba(0,0,0,.3)}' +
    '.bc-new svg{width:14px;height:14px}' +
    '.bc-foot{flex:none;padding:8px 12px 12px;border-top:1px solid var(--bc-line)}' +
    '.bc-note{padding:0 4px 8px;font-size:12px;color:var(--bc-text2)}' +
    '.bc-note.bad{color:var(--bc-bad)}' +
    '.bc-form{display:flex;gap:8px}' +
    '.bc-input{flex:1;min-width:0;height:40px;padding:0 12px;border:1px solid var(--bc-line2);border-radius:10px;background:var(--bc-bg);' +
    'color:var(--bc-text);font:inherit;font-size:14px;outline:none;transition:border-color .15s}' +
    '.bc-input::placeholder{color:var(--bc-muted)}' +
    '.bc-input:focus{border-color:rgba(255,214,51,.5)}' +
    '.bc-send{display:grid;place-items:center;flex:none;width:40px;height:40px;border:0;border-radius:10px;background:var(--bc-text);color:#12110f;cursor:pointer;transition:opacity .15s}' +
    '.bc-send:disabled{background:var(--bc-raised);color:var(--bc-muted);cursor:default}' +
    '.bc-send svg{width:18px;height:18px}' +
    '.bc-as{display:flex;align-items:center;gap:6px;min-height:20px;margin-top:8px;padding:0 4px;font-size:12px;color:var(--bc-muted)}' +
    '.bc-as b{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:500;color:var(--bc-text2)}' +
    '.bc-link{flex:none;padding:0;border:0;background:none;font-size:12px;color:var(--bc-text2);cursor:pointer;text-decoration:underline;' +
    'text-decoration-color:rgba(239,233,222,.3);text-underline-offset:2px}' +
    '.bc-link:hover{color:var(--bc-text)}' +
    '.bc-len{flex:none;margin-left:auto;font:400 11px/1 var(--bc-mono);color:var(--bc-muted)}' +
    '.bc-len.full{color:var(--bc-bad)}' +
    '.bc-rename{display:flex;gap:8px;margin-top:8px}' +
    '.bc-rename .bc-input{height:32px;font-size:13px;border-radius:8px}' +
    '.bc-rename button{flex:none;height:32px;padding:0 12px;border:1px solid var(--bc-line2);border-radius:8px;background:var(--bc-raised);font-size:13px;cursor:pointer}' +
    '.bc-rename button.bc-ok{border-color:transparent;background:var(--bc-text);color:#12110f;font-weight:500}' +
    '@keyframes bc-in{from{opacity:0;transform:translateY(8px)}}' +
    '@keyframes bc-pop{from{opacity:0;transform:translateY(8px) scale(.98)}}' +
    '@keyframes bc-fresh{from{opacity:0;transform:translateY(4px)}}' +
    '@media (max-width:560px){' +
    '.bc-launch{right:16px;bottom:16px}' +
    '.bc.in-place .bc-launch{width:30px;height:44px;margin-top:-22px;border-radius:8px 0 0 8px}' +
    '.bc-panel,.bc.in-place .bc-panel{top:auto;left:8px;right:8px;bottom:8px;width:auto;height:min(560px,72vh,calc(100vh - 16px));height:min(560px,72dvh,calc(100dvh - 16px));transform-origin:50% 100%}' +
    '.bc-input,.bc-rename .bc-input{font-size:16px}}' +
    '@media (prefers-reduced-motion:reduce){.bc-launch,.bc-panel,.bc-msg.fresh{animation:none;transition:none}}';

  var ICON = {
    chat: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
    close: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>',
    send: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12 7-7 7 7M12 19V5"/></svg>',
    down: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14M19 12l-7 7-7-7"/></svg>'
  };

  // ── the parts ────────────────────────────────────────────────────
  var ui = {};
  function el(tag, cls, text) {
    var e = D.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function build() {
    var st = el('style');
    st.id = 'bc-css';
    st.textContent = css;
    D.head.appendChild(st);
    var box = ui.box = el('div', 'bc');
    // static markup only: nothing typed by anyone goes through innerHTML
    box.innerHTML =
      '<button type="button" class="bc-launch" aria-expanded="false" aria-controls="bc-panel" aria-label="Chat">' + ICON.chat +
      '<span class="bc-word">Chat</span><span class="bc-count" hidden><i aria-hidden="true"></i><span></span></span>' +
      '<span class="bc-badge" aria-hidden="true" hidden></span></button>' +
      '<section class="bc-panel" id="bc-panel" role="dialog" aria-label="Chat" hidden>' +
      '<div class="bc-head"><span class="bc-title">Chat</span><span class="bc-state"><i aria-hidden="true"></i><span>Connecting</span></span>' +
      '<button type="button" class="bc-x" aria-label="Close chat">' + ICON.close + '</button></div>' +
      '<div class="bc-body"><div class="bc-list" role="log" aria-label="Messages"></div>' +
      '<button type="button" class="bc-new" hidden>' + ICON.down + 'New messages</button></div>' +
      '<div class="bc-foot"><div class="bc-note" role="status" hidden></div>' +
      '<form class="bc-form" autocomplete="off"><input class="bc-input" type="text" maxlength="240" placeholder="Message" aria-label="Message" enterkeyhint="send">' +
      '<button type="submit" class="bc-send" aria-label="Send" disabled>' + ICON.send + '</button></form>' +
      '<div class="bc-as"><span>Chatting as</span><b></b><button type="button" class="bc-link bc-change">Change</button><span class="bc-len" hidden></span></div>' +
      '<form class="bc-rename" autocomplete="off" hidden><input class="bc-input" type="text" maxlength="20" aria-label="Your name in chat">' +
      '<button type="button" class="bc-cancel">Cancel</button><button type="submit" class="bc-ok">Save</button></form></div></section>';
    ui.launch = box.querySelector('.bc-launch');
    ui.count = box.querySelector('.bc-count');
    ui.badge = box.querySelector('.bc-badge');
    ui.panel = box.querySelector('.bc-panel');
    ui.state = box.querySelector('.bc-state');
    ui.list = box.querySelector('.bc-list');
    ui.fresh = box.querySelector('.bc-new');
    ui.note = box.querySelector('.bc-note');
    ui.form = box.querySelector('.bc-form');
    ui.input = ui.form.querySelector('.bc-input');
    ui.send = ui.form.querySelector('.bc-send');
    ui.as = box.querySelector('.bc-as');
    ui.len = box.querySelector('.bc-len');
    ui.rename = box.querySelector('.bc-rename');
    ui.nameIn = ui.rename.querySelector('.bc-input');

    ui.launch.addEventListener('click', function () { setOpen(!S.open); });
    box.querySelector('.bc-x').addEventListener('click', function () { setOpen(false, true); });
    ui.form.addEventListener('submit', function (e) { e.preventDefault(); say(); });
    ui.input.addEventListener('input', typed);
    ui.fresh.addEventListener('click', function () { toBottom(); });
    ui.list.addEventListener('scroll', function () { if (nearBottom()) ui.fresh.hidden = true; });
    box.querySelector('.bc-change').addEventListener('click', function () { renaming(true); });
    ui.rename.querySelector('.bc-cancel').addEventListener('click', function () { renaming(false); });
    ui.rename.addEventListener('submit', function (e) { e.preventDefault(); rename(); });
    box.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape') return;
      e.stopPropagation();
      if (!ui.rename.hidden) { renaming(false); return; }
      if (S.open) setOpen(false, true);
    });
    // a click anywhere else (the page, not a game frame) shuts it
    D.addEventListener('pointerdown', function (e) {
      if (S.open && !box.contains(e.target)) setOpen(false);
    });
    // the frame taking focus (a click into a game) shuts it too
    window.addEventListener('blur', function () {
      setTimeout(function () { if (S.open && D.activeElement && D.activeElement.tagName === 'IFRAME') setOpen(false); }, 0);
    });
    window.addEventListener('storage', function (e) { if (e.key === 'player-name') nameChanged(); });
    D.body.appendChild(box);
    drawAs();
    drawCount();
  }

  // ── opening and shutting ─────────────────────────────────────────
  var coarse = window.matchMedia && matchMedia('(pointer: coarse)').matches;
  function setOpen(on, refocus) {
    if (on === S.open) return;
    S.open = on;
    ui.panel.hidden = !on;
    ui.launch.setAttribute('aria-expanded', on ? 'true' : 'false');
    if (on) {
      S.want = true;
      S.busy = false;
      try { sessionStorage.setItem('bs-chat', '1'); } catch (e) {}
      connect();
      S.unread = 0; S.pinged = false;
      drawBadge();
      drawState();
      toBottom();
      if (!coarse) ui.input.focus();
    } else {
      renaming(false);
      if (refocus) giveBack();
    }
  }
  // focus goes back where it came from: the place's frame, or the button
  function giveBack() {
    var f = S.place && D.getElementById('app');
    if (f) { try { f.focus(); f.contentWindow.focus(); return; } catch (e) {} }
    ui.launch.focus();
  }

  // ── the connection ───────────────────────────────────────────────
  function candidates() {
    var out = web ? [(location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/chat'] : [];
    if (!web || location.origin !== HOME) out.push(HOME_WS);
    return out;
  }
  function connect() {
    if (!S.want || S.busy || S.place === 'vault') return;
    if (S.ws && S.ws.readyState <= 1) return;
    clearTimeout(S.retryT);
    var urls = S.url ? [S.url] : candidates(), i = 0;
    (function next() {
      if (i >= urls.length) { later(); return; }
      var url = urls[i++], ws, opened = false;
      try { ws = new WebSocket(url); } catch (e) { next(); return; }
      S.ws = ws;
      drawState();
      ws.onopen = function () {
        if (S.ws !== ws) { ws.close(); return; }
        opened = true; S.url = url; S.connected = true; S.retry = 0;
        clearInterval(S.pingT);
        S.pingT = setInterval(function () { send({ t: 'ping' }); }, 25000);
        hello('hi');
        status();
        drawState();
      };
      ws.onmessage = function (e) {
        if (S.ws !== ws) return;
        var m; try { m = JSON.parse(e.data); } catch (x) { return; }
        if (m && typeof m === 'object') onMessage(m);
      };
      ws.onclose = function () {
        if (S.ws !== ws) return;
        clearInterval(S.pingT);
        S.ws = null; S.connected = false;
        if (!opened) { next(); return; }       // this address never answered: try the next
        drawState();
        later();
      };
    })();
  }
  // a dropped connection comes back on its own, backing off to 15 s
  function later() {
    clearTimeout(S.retryT);
    drawState();
    if (!S.want || S.busy || S.place === 'vault') return;
    var wait = Math.min(15000, 1000 * Math.pow(2, S.retry++));
    S.retryT = setTimeout(connect, wait);
  }
  // hang up on purpose (into the vault, which has its own)
  function hangUp() {
    clearTimeout(S.retryT);
    clearInterval(S.pingT);
    var ws = S.ws;
    S.ws = null; S.connected = false;
    if (ws) try { ws.close(); } catch (e) {}
    drawState();
  }
  function send(obj) {
    if (S.ws && S.ws.readyState === 1) { S.ws.send(JSON.stringify(obj)); return true; }
    return false;
  }
  // who we are: on connecting, and whenever the name changes
  function hello(t) {
    var m = { t: t, name: myName() }, key = ownerKey();
    if (skipper()) m.skipper = true;
    if (key) m.key = key;
    send(m);
  }
  // the place open, for the vault's list of who is playing what. This page
  // can't share a screen, so nobody is offered a watch.
  function status() {
    var g = GAMES[S.place];
    var base = web ? location.origin : HOME;
    send({ t: 'status', share: false, game: g ? { name: g, url: base + PATHS[S.place] } : null });
  }

  function onMessage(m) {
    switch (m.t) {
      case 'hello':
        S.msgs = Array.isArray(m.history) ? m.history.slice(-200) : [];
        S.online = +m.online || 0;
        drawAll();
        drawState();
        drawCount();
        break;
      case 'msg': {
        var x = m.m;
        if (!x || typeof x !== 'object') break;
        var prev = S.msgs[S.msgs.length - 1];
        S.msgs.push(x);
        if (S.msgs.length > 200) S.msgs.shift();
        var mine = !!(x.n && S.mine[x.n]);
        append(x, prev, mine);
        if (!mine && !S.open) {
          S.unread++;
          if (mentionsMe(x)) S.pinged = true;
          drawBadge();
        }
        break;
      }
      case 'roster':
        S.online = +m.online || 0;
        drawState();
        drawCount();
        break;
      case 'you': {
        var was = S.me;
        S.me = String(m.name || '');
        drawAs();
        // answered without looking at the name asked for: a rename too soon
        // after the last one. Ask again once the server's gap has passed.
        if (!('asked' in m) && S.me !== myName() && !S.renameT)
          S.renameT = setTimeout(function () { S.renameT = null; if (S.connected) hello('name'); }, 2200);
        // the name asked for can't be used: say what we are called instead
        if (m.asked && S.me !== m.asked && S.me !== was) note('That name can’t be used in chat, so you’re ' + S.me, true);
        break;
      }
      case 'filtered': note('Some of that was filtered', true); break;
      case 'err':
        if (m.code === 'busy') { S.busy = true; S.want = false; }
        note(String(m.msg || 'Something went wrong'), true);
        break;
      case 'del':
        S.msgs = S.msgs.filter(function (x) { return x.id !== m.id; });
        drawAll();
        break;
      case 'clear': S.msgs = []; drawAll(); break;
      case 'unmuted': note('You’ve been unmuted, so you can chat again'); break;
      // someone in the vault asking you to play a game with them: that needs
      // the vault, so the answer is no
      case 'rq':
        if (m.rid) send({ t: 'rq-reply', rid: String(m.rid), ok: false, why: 'missing' });
        break;
    }
  }

  // ── messages ─────────────────────────────────────────────────────
  function hue(name) {
    var h = 0;
    for (var i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) % 360;
    return h;
  }
  function hhmm(d) { return ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2); }
  function dayKey(at) { var d = new Date(at || Date.now()); return d.getFullYear() + '-' + d.getMonth() + '-' + d.getDate(); }
  function dayLabel(at) {
    var d = new Date(at || Date.now()), n = new Date();
    var days = Math.round((new Date(n.getFullYear(), n.getMonth(), n.getDate()) - new Date(d.getFullYear(), d.getMonth(), d.getDate())) / 864e5);
    return days <= 0 ? 'Today' : days === 1 ? 'Yesterday' : d.toLocaleDateString(undefined, { weekday: 'long', month: 'short', day: 'numeric' });
  }
  // messages a few minutes apart from the same person share one name line
  function sameGroup(a, b) {
    if (!a) return false;
    return String(a.name || '') === String(b.name || '') && !!a.owner === !!b.owner &&
      Math.abs((b.at || 0) - (a.at || 0)) < 5 * 60000 && dayKey(a.at) === dayKey(b.at);
  }
  function mentionsMe(m) {
    if (!S.me || !Array.isArray(m.mentions)) return false;
    var me = S.me.toLowerCase();
    return m.mentions.some(function (n) { return String(n).toLowerCase() === me; });
  }
  function tag(cls, text, path, title) {
    var t = el('span', 'bc-tag' + (cls ? ' ' + cls : ''));
    if (path) {
      var ns = 'http://www.w3.org/2000/svg', svg = D.createElementNS(ns, 'svg'), p = D.createElementNS(ns, 'path');
      svg.setAttribute('viewBox', path[0]);
      svg.setAttribute('aria-hidden', 'true');
      p.setAttribute('d', path[1]);
      svg.appendChild(p);
      t.appendChild(svg);
    }
    t.appendChild(D.createTextNode(text));
    if (title) t.title = title;
    return t;
  }
  var CROWN = ['0 0 16 12', 'M1 9.2 2.3 2.6 5.6 5.7 8 1 10.4 5.7 13.7 2.6 15 9.2Z M1.6 10.2h12.8v1.6H1.6z'];
  var BLADE = ['0 0 16 16', 'M15 1 5.6 10.4l-1-1L14 1zM4.3 9.6l2.1 2.1-.9.9-.7-.7-2.3 2.3-1-1 2.3-2.3-.7-.7z'];
  // the text, with each @name the server confirmed picked out
  function textOf(m) {
    var box = el('div', 'bc-text'), text = String(m.text || '');
    var names = Array.isArray(m.mentions) ? m.mentions.map(String) : [];
    if (!names.length) { box.textContent = text; return box; }
    var lower = text.toLowerCase(), spans = [];
    names.forEach(function (n) {
      var needle = '@' + n.toLowerCase(), at = lower.indexOf(needle);
      while (at !== -1) { spans.push([at, at + needle.length, n]); at = lower.indexOf(needle, at + needle.length); }
    });
    spans.sort(function (a, b) { return a[0] - b[0]; });
    var pos = 0;
    spans.forEach(function (sp) {
      if (sp[0] < pos) return;
      if (sp[0] > pos) box.appendChild(D.createTextNode(text.slice(pos, sp[0])));
      var at = el('span', 'bc-at', text.slice(sp[0], sp[1]));
      if (S.me && sp[2].toLowerCase() === S.me.toLowerCase()) at.classList.add('me');
      box.appendChild(at);
      pos = sp[1];
    });
    if (pos < text.length) box.appendChild(D.createTextNode(text.slice(pos)));
    return box;
  }
  function row(m, prev, fresh, mine) {
    var r = el('div', 'bc-msg' + (fresh ? ' fresh' : ''));
    var d = new Date(m.at || Date.now());
    if (m.owner) r.classList.add('owner');
    if (sameGroup(prev, m)) r.classList.add('cont');
    else {
      var meta = el('div', 'bc-meta'), name = el('span', 'bc-name', String(m.name || 'Guest'));
      if (!m.owner) name.style.color = 'hsl(' + hue(String(m.name || '')) + ' 70% 62%)';
      meta.appendChild(name);
      if (mine) meta.appendChild(el('span', 'bc-you', 'you'));
      if (m.owner) meta.appendChild(tag('owner', 'Owner', CROWN, 'The owner of BeeSide'));
      if (m.title === 'ronin') meta.appendChild(tag('', 'Ronin Alpha', BLADE, 'Chatting in the Decayed Winter theme'));
      if (m.skipper) meta.appendChild(tag('', 'Tour skipper', null, 'Skipped Bee’s tour'));
      meta.appendChild(el('span', 'bc-time', hhmm(d)));
      r.appendChild(meta);
    }
    var t = textOf(m);
    t.title = hhmm(d);
    r.appendChild(t);
    if (!mine && mentionsMe(m)) r.classList.add('pinged');
    return r;
  }
  function nearBottom() { var l = ui.list; return l.scrollHeight - l.scrollTop - l.clientHeight < 80; }
  function toBottom() { ui.list.scrollTop = ui.list.scrollHeight; ui.fresh.hidden = true; }
  function drawAll() {
    if (!ui.list) return;
    var l = ui.list;
    l.textContent = '';
    l.appendChild(el('p', 'bc-room', 'The same room as the chat in Bee’s Vault'));
    if (!S.msgs.length) { l.appendChild(el('p', 'bc-empty', 'Nobody has said anything yet')); return; }
    var prev = null;
    S.msgs.forEach(function (m) {
      if (!prev || dayKey(prev.at) !== dayKey(m.at)) { l.appendChild(el('div', 'bc-day', dayLabel(m.at))); prev = null; }
      l.appendChild(row(m, prev, false, !!(m.n && S.mine[m.n])));
      prev = m;
    });
    toBottom();
  }
  function append(m, prev, mine) {
    var l = ui.list, stick = nearBottom() || mine;
    var empty = l.querySelector('.bc-empty');
    if (empty) empty.remove();
    if (!prev || dayKey(prev.at) !== dayKey(m.at)) { l.appendChild(el('div', 'bc-day', dayLabel(m.at))); prev = null; }
    l.appendChild(row(m, prev, S.open, mine));
    if (stick) toBottom();
    else if (S.open) ui.fresh.hidden = false;
  }

  // ── saying something ─────────────────────────────────────────────
  function typed() {
    var n = ui.input.value.length;
    ui.send.disabled = !ui.input.value.trim();
    ui.len.hidden = n < 200;
    ui.len.textContent = n + '/240';
    ui.len.classList.toggle('full', n >= 240);
  }
  function say() {
    var text = ui.input.value.replace(/\s+/g, ' ').trim().slice(0, 240);
    if (!text) return;
    var n = Math.random().toString(36).slice(2, 12), key = ownerKey();
    var m = { t: 'say', text: text, name: myName(), n: n };
    if (key) m.key = key;
    if (skipper()) m.skipper = true;
    if (!send(m)) { note('Not connected yet, so that wasn’t sent', true); return; }
    S.mine[n] = 1;
    ui.input.value = '';
    typed();
  }
  function note(text, bad) {
    clearTimeout(S.noteT);
    ui.note.textContent = text;
    ui.note.classList.toggle('bad', !!bad);
    ui.note.hidden = false;
    S.noteT = setTimeout(function () { ui.note.hidden = true; }, 6000);
  }

  // ── the name ─────────────────────────────────────────────────────
  // the vault's own name (player-name), so you are the same person in both
  function drawAs() { if (ui.as) ui.as.querySelector('b').textContent = S.me || myName(); }
  function renaming(on) {
    ui.rename.hidden = !on;
    ui.as.hidden = on;
    if (on) { ui.nameIn.value = myName() === 'Guest' ? '' : myName(); ui.nameIn.placeholder = 'Your name'; ui.nameIn.focus(); ui.nameIn.select(); }
  }
  function rename() {
    var v = ui.nameIn.value.replace(/\s+/g, ' ').trim().slice(0, 20);
    store('player-name', v || 'Guest');
    renaming(false);
    nameChanged();
    ui.input.focus();
  }
  function nameChanged() {
    S.me = '';
    drawAs();
    if (S.connected) hello('name');
  }

  // ── what the corner shows ────────────────────────────────────────
  function drawBadge() {
    if (!ui.badge) return;
    var n = S.unread;
    ui.badge.hidden = !n;
    ui.badge.textContent = n > 99 ? '99+' : String(n);
    ui.badge.classList.toggle('ping', S.pinged);
    ui.launch.setAttribute('aria-label', n ? 'Chat, ' + n + ' new' : 'Chat');
  }
  function drawState() {
    if (!ui.state) return;
    var on = S.connected, t = ui.state.querySelector('span');
    ui.state.classList.toggle('on', on);
    t.textContent = on ? S.online + ' online' : S.busy ? 'Not connected' : S.ws ? 'Connecting' : S.want ? 'Reconnecting' : 'Offline';
  }
  function drawCount() {
    if (!ui.count) return;
    ui.count.hidden = !(S.online > 0);
    ui.count.querySelector('span').textContent = S.online + ' online';
  }

  // ── where you are ────────────────────────────────────────────────
  function setPlace(k) {
    k = PATHS[k] ? k : '';
    if (k === S.place) return;
    var was = S.place;
    S.place = k;
    if (!ui.box) return;
    if (S.open) setOpen(false);
    ui.box.hidden = k === 'vault';
    ui.box.classList.toggle('in-place', !!k);
    if (k === 'vault') hangUp();
    else if (was === 'vault') connect();
    else status();
  }
  // how many are in the room, from the page's own count while not connected
  function online(n) {
    if (S.connected) return;
    S.online = +n || 0;
    drawCount();
  }

  function start() {
    build();
    var k = keyOf(location.pathname) || location.hash.slice(1);
    setPlace(k);
    // opened earlier in this visit: join again straight away, quietly
    try { if (sessionStorage.getItem('bs-chat') === '1') { S.want = true; connect(); } } catch (e) {}
    // a page without the front page's count (a game visited on its own) asks for it
    if (!window.BSShell && window.fetch) {
      var poll = function () {
        if (D.hidden || S.connected) return;
        fetch((web ? '' : HOME) + '/healthz', { cache: 'no-store' }).then(function (r) { return r.json(); })
          .then(function (s) { online(+s.chat || 0); }).catch(function () {});
      };
      setTimeout(poll, 1500);
      setInterval(poll, 30000);
    }
  }

  window.BSChat = { setPlace: setPlace, online: online, open: function () { setOpen(true); } };
  if (D.body) start(); else D.addEventListener('DOMContentLoaded', start);
})();
