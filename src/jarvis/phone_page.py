"""The phone page: one HTML document, one stylesheet, one script, an icon and a manifest.

Kept as constants so the phone server serves exactly these and nothing from disk. The page loads no fonts,
scripts or images from anywhere else, and puts every piece of data on screen with `textContent`.
"""

from __future__ import annotations

from typing import Any

THEME = "#020611"

ICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192">
<rect width="192" height="192" rx="36" fill="#020611"/>
<circle cx="96" cy="96" r="58" fill="none" stroke="#12304f" stroke-width="4"/>
<path d="M96 38a58 58 0 0 1 58 58" fill="none" stroke="#38b6ff" stroke-width="8" stroke-linecap="round"/>
<path d="M96 154a58 58 0 0 1-50-29" fill="none" stroke="#38b6ff" stroke-width="5" stroke-linecap="round"/>
<circle cx="96" cy="96" r="22" fill="#a8e2ff"/><circle cx="96" cy="96" r="34" fill="#38b6ff" opacity=".25"/>
</svg>"""


def manifest(name: str) -> dict[str, Any]:
    return {
        "name": name, "short_name": name[:12], "start_url": "/", "scope": "/", "display": "standalone",
        "background_color": THEME, "theme_color": THEME,
        "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"}],
    }


HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#020611">
<meta name="color-scheme" content="dark">
<title>Jarvis</title>
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" href="/icon.svg" type="image/svg+xml">
<link rel="stylesheet" href="/app.css">
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header class="top">
  <span class="mark" aria-hidden="true"></span>
  <h1 id="name">Jarvis</h1>
  <span id="state" class="chip" role="status">Connecting</span>
</header>

<main id="main" tabindex="-1">
  <section id="pair" class="panel" hidden aria-labelledby="pair-title">
    <h2 id="pair-title">Pair this phone</h2>
    <p class="dim">On the computer, open the Desk, find “Phone on your Wi-Fi” and press <b>Pair a phone</b>. Type the eight-digit code it shows.</p>
    <form id="pair-form" novalidate>
      <label for="pair-code">Pairing code</label>
      <input id="pair-code" name="code" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{8}" maxlength="8" required aria-describedby="pair-error">
      <label for="pair-name">Name for this phone</label>
      <input id="pair-name" name="name" maxlength="40" autocomplete="off" value="My phone" required>
      <button class="btn primary" type="submit">Pair</button>
      <p id="pair-error" class="error" role="alert"></p>
    </form>
    <button class="btn another" type="button" hidden>Another computer</button>
    <p class="fine">This page talks to your computer over your home Wi-Fi without encryption. Use it only on a network you trust.</p>
  </section>

  <div id="desk" hidden>
    <section class="hello" aria-labelledby="greeting">
      <h2 id="greeting"></h2>
      <p id="briefing" class="dim"></p>
    </section>

    <section class="panel" aria-labelledby="ask-title">
      <h2 id="ask-title" class="label">Ask</h2>
      <form id="ask-form" class="row">
        <label class="sr" for="ask-text">Ask Jarvis</label>
        <textarea id="ask-text" rows="2" maxlength="2000" placeholder="Ask for anything…" required></textarea>
        <button id="talk" class="btn icon" type="button" hidden aria-label="Speak your request" aria-pressed="false">Talk</button>
        <button id="ask-send" class="btn primary" type="submit">Send</button>
      </form>
      <p id="ask-reply" class="reply" aria-live="polite"></p>
    </section>

    <section class="panel" data-tabs="home life" aria-labelledby="wx-title">
      <h2 id="wx-title" class="label">Weather <span id="wx-place" class="aside"></span></h2>
      <div id="wx" class="tiles"></div>
      <ul id="wx-notes" class="list"></ul>
    </section>

    <section class="panel" data-tabs="home work" aria-labelledby="todo-title">
      <h2 id="todo-title" class="label">To do <span id="todo-count" class="aside"></span></h2>
      <ul id="todos" class="list"></ul>
      <form id="todo-form" class="row">
        <label class="sr" for="todo-text">New to-do</label>
        <input id="todo-text" maxlength="300" placeholder="Add a to-do…  (@ tomorrow 9am)" required>
        <button class="btn" type="submit" aria-label="Add to-do">Add</button>
      </form>
      <p id="todo-error" class="error" role="alert"></p>
    </section>

    <section class="panel" data-tabs="home life" aria-labelledby="next-title">
      <h2 id="next-title" class="label">Coming up</h2>
      <ul id="agenda" class="list"></ul>
    </section>

    <section class="panel" data-tabs="home comms" aria-labelledby="msg-title">
      <h2 id="msg-title" class="label">Messages <span id="msg-count" class="aside"></span></h2>
      <div id="msg-chips" class="chips"></div>
      <ul id="messages" class="list"></ul>
    </section>

    <section class="panel" data-tabs="home work" aria-labelledby="news-title">
      <h2 id="news-title" class="label">Headlines</h2>
      <ul id="news" class="list"></ul>
    </section>

    <section class="panel" data-tabs="life you" aria-labelledby="health-title">
      <h2 id="health-title" class="label">Health today</h2>
      <div id="health" class="tiles"></div>
    </section>

    <section class="panel" data-tabs="you" aria-labelledby="you-title">
      <h2 id="you-title" class="label">This phone</h2>
      <p class="dim">Paired with your computer over home Wi-Fi. Actions that need approval are approved on the computer.</p>
      <button class="btn another" type="button" hidden>Another computer</button>
      <button id="unpair" class="btn danger" type="button">Unpair this phone</button>
    </section>
  </div>
</main>

<nav id="tabs" class="tabs" hidden aria-label="Sections">
  <button type="button" data-tab="home" aria-current="page">Home</button>
  <button type="button" data-tab="life">Life</button>
  <button type="button" data-tab="comms">Comms</button>
  <button type="button" data-tab="work">Work</button>
  <button type="button" data-tab="you">You</button>
</nav>
<script src="/app.js" defer></script>
</body>
</html>
"""

CSS = """
:root {
  --void: #020611; --deep: #06101d; --panel: #071628; --raised: #0c223e; --line: #12304f; --line-strong: #1f4d7a;
  --text: #e3f1ff; --dim: #9cbcdb; --faint: #7095ba; --ion: #38b6ff; --bright: #a8e2ff; --amber: #ffb547;
  --danger: #ff5c6c; --ok: #4fe3a1;
  --mono: ui-monospace, "JetBrains Mono", Consolas, monospace;
  --sans: system-ui, "Segoe UI", Roboto, sans-serif;
}
* { box-sizing: border-box; margin: 0; }
[hidden] { display: none !important; }
html { background: var(--void); color-scheme: dark; }
body {
  min-height: 100dvh; font: 16px/1.5 var(--sans); color: var(--text);
  background: radial-gradient(120% 60% at 50% 0%, #0a2340 0%, var(--void) 60%) fixed;
  padding: env(safe-area-inset-top) env(safe-area-inset-right) calc(72px + env(safe-area-inset-bottom)) env(safe-area-inset-left);
}
:focus-visible { outline: 2px solid var(--bright); outline-offset: 2px; }
.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
.skip { position: absolute; left: 8px; top: -60px; background: var(--ion); color: var(--void); padding: 8px 12px; z-index: 5; }
.skip:focus { top: 8px; }
.top { display: flex; align-items: center; gap: 10px; padding: 14px 16px 8px; }
.top h1 { font: 600 15px/1 var(--sans); letter-spacing: 0.3em; text-transform: uppercase; margin-right: auto; }
.mark { width: 10px; height: 10px; border: 1px solid var(--ion); transform: rotate(45deg); box-shadow: 0 0 10px var(--ion); }
.chip { font: 500 11px/1 var(--mono); letter-spacing: 0.1em; text-transform: uppercase; padding: 6px 8px; border: 1px solid var(--line-strong); color: var(--dim); }
.chip.ok { border-color: var(--ok); color: var(--ok); } .chip.bad { border-color: var(--danger); color: var(--danger); }
main { display: grid; gap: 12px; padding: 4px 12px 12px; max-width: 520px; margin: 0 auto; outline: none; }
#desk { display: grid; gap: 12px; }
.hello { padding: 8px 4px 0; }
.hello h2 { font: 600 24px/1.2 var(--sans); letter-spacing: 0.04em; text-shadow: 0 0 18px rgba(56, 182, 255, 0.5); }
.dim { color: var(--dim); } .fine { color: var(--faint); font-size: 13px; margin-top: 12px; }
.panel { display: grid; gap: 10px; padding: 14px; background: linear-gradient(170deg, var(--raised), var(--panel)); border: 1px solid var(--line); animation: rise 420ms cubic-bezier(0.16, 1, 0.3, 1) both; }
@keyframes rise { from { opacity: 0; transform: translateY(8px); } }
.label { display: flex; align-items: baseline; gap: 8px; font: 600 11px/1 var(--mono); letter-spacing: 0.2em; text-transform: uppercase; color: var(--bright); }
.panel > h2:not(.label) { font: 600 18px/1.3 var(--sans); }
.aside { margin-left: auto; font-weight: 400; letter-spacing: 0.04em; text-transform: none; color: var(--dim); }
label { font: 600 11px/1 var(--mono); letter-spacing: 0.14em; text-transform: uppercase; color: var(--faint); }
form { display: grid; gap: 8px; }
.row { grid-template-columns: minmax(0, 1fr) auto; align-items: end; }
#ask-form { grid-template-columns: minmax(0, 1fr) auto auto; }
input, textarea {
  width: 100%; min-height: 44px; padding: 10px 12px; font: 16px/1.4 var(--sans); color: var(--text);
  background: var(--deep); border: 1px solid var(--line-strong); border-radius: 0; resize: vertical;
}
input:focus, textarea:focus { border-color: var(--ion); outline: none; box-shadow: 0 0 12px rgba(56, 182, 255, 0.5); }
#pair-code { font: 600 26px/1.2 var(--mono); letter-spacing: 0.3em; text-align: center; }
.btn {
  min-height: 44px; min-width: 44px; padding: 0 16px; font: 600 12px/1 var(--mono); letter-spacing: 0.12em; text-transform: uppercase;
  color: var(--text); background: var(--raised); border: 1px solid var(--line-strong); cursor: pointer;
}
.btn:active { transform: scale(0.97); } .btn:disabled { opacity: 0.45; }
.btn.primary { background: var(--ion); border-color: var(--ion); color: var(--void); }
.btn.danger { border-color: var(--danger); color: var(--danger); background: rgba(255, 92, 108, 0.1); justify-self: start; }
.btn.another { justify-self: start; }
.btn.icon[aria-pressed="true"] { border-color: var(--ok); color: var(--ok); box-shadow: 0 0 12px var(--ok); }
.error { color: var(--danger); font-size: 14px; min-height: 0; } .error:empty { display: none; }
.reply { white-space: pre-wrap; overflow-wrap: anywhere; border-left: 2px solid var(--ion); padding-left: 10px; } .reply:empty { display: none; }
.reply.busy { color: var(--dim); border-left-color: var(--amber); }
.tiles { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.tile { display: grid; gap: 2px; padding: 10px; background: var(--deep); border: 1px solid var(--line); border-left: 2px solid var(--ion); min-width: 0; }
.tile b { font: 600 24px/1.1 var(--sans); font-variant-numeric: tabular-nums; }
.tile span { font: 600 10px/1.3 var(--mono); letter-spacing: 0.12em; text-transform: uppercase; color: var(--bright); }
.tile i { font-style: normal; font-size: 12px; color: var(--dim); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tile.warn { border-left-color: var(--amber); } .tile.bad { border-left-color: var(--danger); }
.list { list-style: none; padding: 0; display: grid; }
.list li { display: flex; align-items: center; gap: 10px; min-height: 44px; padding: 8px 0; border-bottom: 1px solid var(--line); min-width: 0; }
.list li:last-child { border-bottom: 0; }
.list .main { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.list .meta { flex: none; font: 500 11px/1.3 var(--mono); color: var(--faint); text-align: right; }
.list .sub { display: block; font-size: 13px; color: var(--dim); }
.list li.unread .main { font-weight: 600; }
.list li.overdue .meta, .list li.warning .meta { color: var(--danger); } .list li.today .meta, .list li.caution .meta { color: var(--amber); }
.list li.empty { color: var(--dim); min-height: 0; }
.check { flex: none; width: 44px; height: 44px; margin: -8px 0 -8px -8px; display: grid; place-items: center; background: none; border: 0; cursor: pointer; }
.check::before { content: ""; width: 20px; height: 20px; border: 1px solid var(--line-strong); }
.check:active::before { border-color: var(--ok); background: var(--ok); }
.chips { display: flex; flex-wrap: wrap; gap: 6px; } .chips:empty { display: none; }
.chips span { padding: 4px 8px; border: 1px solid var(--line-strong); font: 500 11px/1.2 var(--mono); text-transform: uppercase; letter-spacing: 0.08em; color: var(--dim); }
.tabs {
  position: fixed; left: 0; right: 0; bottom: 0; display: grid; grid-template-columns: repeat(5, 1fr);
  padding-bottom: env(safe-area-inset-bottom); background: rgba(2, 6, 17, 0.94); border-top: 1px solid var(--line-strong);
}
.tabs button { min-height: 56px; background: none; border: 0; border-top: 2px solid transparent; color: var(--faint); font: 600 11px/1 var(--mono); letter-spacing: 0.14em; text-transform: uppercase; cursor: pointer; }
.tabs button[aria-current="page"] { color: var(--bright); border-top-color: var(--ion); text-shadow: 0 0 10px var(--ion); }
@media (prefers-reduced-motion: reduce) { .panel { animation: none; } .btn:active { transform: none; } }
"""

JS = r"""
'use strict';
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var tab = 'home';
  var timer = 0;
  var unpairArmed = false;

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }
  function setState(text, kind) { var s = $('state'); s.textContent = text; s.className = 'chip' + (kind ? ' ' + kind : ''); }
  function num(v, digits) { return (v === null || v === undefined || isNaN(v)) ? '—' : Number(v).toFixed(digits || 0); }

  function api(path, body) {
    var opts = { method: body ? 'POST' : 'GET', credentials: 'same-origin', cache: 'no-store', headers: { 'X-Jarvis-Phone': '1' } };
    if (body) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
    return fetch(path, opts).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) { var err = new Error(data.error || 'The computer did not answer.'); err.status = res.status; throw err; }
        return data;
      });
    });
  }

  function when(iso) {
    if (!iso) return '';
    var d = new Date(iso.length === 10 ? iso + 'T12:00' : iso);
    if (isNaN(d.getTime())) return '';
    var today = new Date();
    var days = Math.round((new Date(d.toDateString()) - new Date(today.toDateString())) / 86400000);
    var day = days === 0 ? 'Today' : days === 1 ? 'Tomorrow' : days === -1 ? 'Yesterday'
      : d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
    return iso.length > 10 ? day + ' ' + iso.slice(11, 16) : day;
  }

  function row(list, cls, main, sub, meta) {
    var li = el('li', cls);
    var body = el('span', 'main', main);
    if (sub) body.appendChild(el('span', 'sub', sub));
    li.appendChild(body);
    if (meta) li.appendChild(el('span', 'meta', meta));
    list.appendChild(li);
    return li;
  }
  function empty(list, text) { list.appendChild(el('li', 'empty', text)); }
  function tile(box, value, label, sub, cls) {
    var t = el('div', 'tile' + (cls ? ' ' + cls : ''));
    t.appendChild(el('b', '', value)); t.appendChild(el('span', '', label));
    if (sub) t.appendChild(el('i', '', sub));
    box.appendChild(t);
  }

  function render(d) {
    $('greeting').textContent = d.greeting || 'Hello';
    $('briefing').textContent = d.briefing || '';

    var wx = $('wx'), notes = $('wx-notes');
    clear(wx); clear(notes);
    if (d.weather) {
      var w = d.weather;
      $('wx-place').textContent = w.place || '';
      tile(wx, num(w.temperature) + '°', 'now', (w.condition || '').toLowerCase());
      tile(wx, num(w.feels_like) + '°', 'feels like', num(w.low) + '–' + num(w.high) + '° today');
      var aqiClass = w.aqi > 150 ? 'bad' : w.aqi > 100 ? 'warn' : '';
      tile(wx, num(w.aqi), 'air · US AQI', (w.aqi_category || 'not available').toLowerCase(), aqiClass);
      tile(wx, num(w.humidity) + '%', 'humidity');
      tile(wx, num(w.rain_chance) + '%', 'rain today');
      (w.advisories || []).forEach(function (a) { row(notes, a.level, a.title); });
    } else {
      $('wx-place').textContent = '';
      empty(notes, d.weather_error || 'Weather is not available.');
    }

    var todos = $('todos'); clear(todos);
    var t = d.todos || { items: [] };
    $('todo-count').textContent = t.count ? t.count + ' open' + (t.overdue ? ' · ' + t.overdue + ' past due' : '') : '';
    if (!t.items.length) empty(todos, 'Nothing to do.');
    t.items.forEach(function (item) {
      var li = el('li', item.state);
      var check = el('button', 'check'); check.type = 'button';
      check.setAttribute('aria-label', 'Mark done: ' + item.title);
      check.addEventListener('click', function () { check.disabled = true; change({ action: 'done', id: item.id }); });
      li.appendChild(check);
      li.appendChild(el('span', 'main', (item.priority === 'high' ? '! ' : '') + item.title));
      if (item.due) li.appendChild(el('span', 'meta', when(item.due)));
      todos.appendChild(li);
    });

    var agenda = $('agenda'); clear(agenda);
    if (!(d.agenda || []).length) empty(agenda, 'Nothing scheduled for today or tomorrow.');
    (d.agenda || []).forEach(function (e) { row(agenda, '', e.title, e.kind, when(e.time)); });

    var inbox = d.inbox || { latest: [], by_channel: {} };
    $('msg-count').textContent = (inbox.total_unread || 0) + ' unread' + (inbox.urgent_unread ? ' · ' + inbox.urgent_unread + ' urgent' : '');
    var chips = $('msg-chips'); clear(chips);
    Object.keys(inbox.by_channel || {}).forEach(function (c) { chips.appendChild(el('span', '', inbox.by_channel[c] + ' ' + c)); });
    var messages = $('messages'); clear(messages);
    if (!inbox.latest.length) empty(messages, (inbox.connected || []).length ? 'All caught up.' : 'No channel is connected yet.');
    inbox.latest.forEach(function (m) { row(messages, (m.read ? '' : 'unread') + (m.urgent ? ' today' : ''), m.subject, m.sender + ' · ' + m.channel, when(m.time)); });

    var news = $('news'); clear(news);
    if (!(d.news || []).length) empty(news, 'No headlines yet. Follow feeds from the Desk on the computer.');
    (d.news || []).forEach(function (n) { row(news, n.severity, n.title, n.source, when(n.time)); });

    var health = $('health'); clear(health);
    if (!(d.health || []).length) health.appendChild(el('p', 'dim', 'Nothing logged today.'));
    (d.health || []).forEach(function (h) { tile(health, num(h.total, h.total % 1 ? 1 : 0), h.activity, h.unit === h.activity ? '' : h.unit); });
  }

  function showTab(name) {
    tab = name;
    Array.prototype.forEach.call(document.querySelectorAll('#desk [data-tabs]'), function (card) {
      card.hidden = card.getAttribute('data-tabs').split(' ').indexOf(name) < 0;
    });
    Array.prototype.forEach.call(document.querySelectorAll('#tabs button'), function (b) {
      if (b.getAttribute('data-tab') === name) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
    });
  }

  function showPair(message) {
    window.clearInterval(timer);
    $('desk').hidden = true; $('tabs').hidden = true; $('pair').hidden = false;
    $('pair-error').textContent = message || '';
    setState('Not paired', 'bad');
  }

  function load() {
    return api('/api/desk').then(function (d) {
      $('pair').hidden = true; $('desk').hidden = false; $('tabs').hidden = false;
      render(d); showTab(tab); setState('Connected', 'ok');
    }).catch(function (err) {
      if (err.status === 401) showPair(''); else setState('Offline', 'bad');
    });
  }

  function change(body) {
    $('todo-error').textContent = '';
    return api('/api/todo', body).then(function (res) { if (res.desk) { render(res.desk); showTab(tab); } })
      .catch(function (err) { if (err.status === 401) showPair(''); else { $('todo-error').textContent = err.message; load(); } });
  }

  function start() {
    load();
    window.clearInterval(timer);
    timer = window.setInterval(function () { if (!document.hidden && !$('desk').hidden) load(); }, 30000);
  }

  $('pair-form').addEventListener('submit', function (e) {
    e.preventDefault();
    var code = $('pair-code').value.replace(/\D/g, '');
    if (code.length !== 8) { $('pair-error').textContent = 'Type the eight digits shown on the computer.'; $('pair-code').focus(); return; }
    api('/api/pair', { code: code, name: $('pair-name').value.trim() || 'Phone' }).then(function () {
      $('pair-code').value = ''; start();
    }).catch(function (err) { $('pair-error').textContent = err.message; $('pair-code').focus(); });
  });

  $('todo-form').addEventListener('submit', function (e) {
    e.preventDefault();
    var text = $('todo-text').value.trim();
    if (!text) return;
    change({ action: 'add', text: text }).then(function () { if (!$('todo-error').textContent) $('todo-text').value = ''; });
  });

  $('ask-form').addEventListener('submit', function (e) {
    e.preventDefault();
    var text = $('ask-text').value.trim();
    if (!text) return;
    var reply = $('ask-reply'), send = $('ask-send');
    reply.className = 'reply busy'; reply.textContent = 'Working…'; send.disabled = true;
    api('/api/ask', { text: text }).then(function (res) {
      reply.className = 'reply'; reply.textContent = res.reply || 'Done.'; $('ask-text').value = ''; load();
    }).catch(function (err) {
      reply.className = 'reply'; reply.textContent = err.message;
      if (err.status === 401) showPair('');
    }).then(function () { send.disabled = false; });
  });

  $('unpair').addEventListener('click', function () {
    var button = $('unpair');
    if (!unpairArmed) {
      unpairArmed = true; button.textContent = 'Tap again to unpair';
      window.setTimeout(function () { unpairArmed = false; button.textContent = 'Unpair this phone'; }, 4000);
      return;
    }
    api('/api/unpair', {}).then(function () { unpairArmed = false; button.textContent = 'Unpair this phone'; showPair('This phone is no longer paired.'); })
      .catch(function (err) { button.textContent = err.message; });
  });

  Array.prototype.forEach.call(document.querySelectorAll('#tabs button'), function (b) {
    b.addEventListener('click', function () { showTab(b.getAttribute('data-tab')); $('main').focus({ preventScroll: true }); window.scrollTo(0, 0); });
  });

  // Speech-to-text needs a secure page in most phone browsers; this page is plain HTTP, so the button only
  // appears where the browser really offers it, or in the Android app (android/), which lends the phone's own.
  var phoneApp = window.JarvisApp;
  if (phoneApp) {
    $('talk').hidden = false;
    $('talk').addEventListener('click', function () { phoneApp.talk(); });
    Array.prototype.forEach.call(document.querySelectorAll('.another'), function (b) {
      b.hidden = false; b.addEventListener('click', function () { phoneApp.another(); });
    });
  }
  var Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!phoneApp && Recognition && window.isSecureContext) {
    var talk = $('talk'), rec = null;
    talk.hidden = false;
    talk.addEventListener('click', function () {
      if (rec) { rec.stop(); return; }
      rec = new Recognition(); rec.lang = navigator.language || 'en-US'; rec.interimResults = false;
      talk.setAttribute('aria-pressed', 'true');
      rec.onresult = function (ev) { $('ask-text').value = ev.results[0][0].transcript; };
      rec.onend = rec.onerror = function () { rec = null; talk.setAttribute('aria-pressed', 'false'); $('ask-text').focus(); };
      rec.start();
    });
  }

  document.addEventListener('visibilitychange', function () { if (!document.hidden && !$('desk').hidden) load(); });

  api('/api/hello').then(function (res) {
    $('name').textContent = res.name || 'Jarvis'; document.title = res.name || 'Jarvis';
    if (res.paired) start(); else showPair('');
  }).catch(function () { setState('Offline', 'bad'); showPair('The computer could not be reached. Check that this phone is on the same Wi-Fi.'); });
})();
"""
