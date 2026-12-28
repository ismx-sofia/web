/* SofIA website behaviour. Pages are prerendered per language by tools/build.py; this script only adds
   interaction (carousels, tabs, audience picker, copy), the Portuguese variant switch, the language
   suggestion on the Spanish root and the deep-link router of 404.html. Everything it needs arrives in
   window.SOFIA, written by the build. */
(function () {
  var S = window.SOFIA || {};
  var html = document.documentElement;

  function store(key, value) { try { if (value === undefined) return localStorage.getItem(key); localStorage.setItem(key, value); } catch (e) { return null; } }

  /* Text of a rendered string, entities decoded (for aria-label and the title). */
  function plain(v) { var t = document.createElement('textarea'); t.innerHTML = v.replace(/<[^>]+>/g, ''); return t.value; }

  /* Replace every translatable node with the strings of `dict` (already rendered by the build). */
  function applyDict(dict) {
    document.querySelectorAll('[data-i18n]').forEach(function (el) { var v = dict[el.dataset.i18n]; if (v != null) el.innerHTML = v; });
    document.querySelectorAll('[data-i18n-aria]').forEach(function (el) { var v = dict[el.dataset.i18nAria]; if (v != null) el.setAttribute('aria-label', plain(v)); });
    document.querySelectorAll('[data-i18n-title]').forEach(function (el) { var v = dict[el.dataset.i18nTitle]; if (v != null) document.title = plain(v); });
  }

  /* ---------- Portuguese: /pt/ is prerendered in pt-BR; the head script picked the variant ---------- */
  try {
    if (S.variant && html.lang === S.variant.lang) {
      applyDict(S.variant.dict); S.aud = S.variant.aud;
      /* The example entries are images drawn per language (tools/cards.mts): take the variant's. */
      document.querySelectorAll('img[data-card]').forEach(function (img) {
        img.src = img.getAttribute('src').replace(/\/cards\/[^/]+\//, '/cards/' + S.variant.lang + '/');
      });
    }
    /* A translated legal text carries both Portuguese versions; show the one the head script picked. */
    document.querySelectorAll('[data-v]').forEach(function (el) {
      var shown = el.getAttribute('data-v') === html.lang;
      el.hidden = !shown;
      /* Only the shown text owns the ids, so the contents and the #anchors land on it. */
      el.querySelectorAll(shown ? '[data-id]' : '[id]').forEach(function (n) {
        if (shown) { n.id = n.getAttribute('data-id'); n.removeAttribute('data-id'); }
        else { n.setAttribute('data-id', n.id); n.removeAttribute('id'); }
      });
    });
  } finally {
    html.classList.remove('pt-swap');
  }

  /* ---------- language suggestion on the Spanish root ---------- */
  if (S.suggest) {
    var box = document.getElementById('suggest');
    var dismissed = store('sofia-suggest') === 'no';
    var wanted = (navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || 'es']);
    var pick = null;
    for (var i = 0; i < wanted.length && !pick; i++) {
      var code = String(wanted[i]).toLowerCase().slice(0, 2);
      if (code === 'es') break;
      if (S.suggest[code]) pick = S.suggest[code];
    }
    if (box && pick && !dismissed) {
      box.querySelector('p').textContent = pick.text;
      box.setAttribute('lang', pick.lang);
      var go = box.querySelector('a'); go.textContent = pick.go; go.href = pick.href;
      var x = box.querySelector('.x'); x.setAttribute('aria-label', pick.close); x.title = pick.close;
      x.addEventListener('click', function () { box.hidden = true; store('sofia-suggest', 'no'); });
      box.hidden = false;
    }
  }

  /* ---------- 404: language by browser, then the deep-link router ---------- */
  if (S.router) {
    var langs = (navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || 'es']);
    var chosen = null;
    for (var j = 0; j < langs.length && !chosen; j++) {
      var l = String(langs[j]);
      if (/^pt-pt/i.test(l) && S.dicts['pt-PT']) chosen = 'pt-PT';
      else if (S.dicts[l.slice(0, 2).toLowerCase()]) chosen = l.slice(0, 2).toLowerCase();
    }
    if (chosen && chosen !== 'es') {
      applyDict(S.dicts[chosen]); html.lang = S.langTags[chosen] || chosen; S.aud = null;
      /* The language button says the language the page is in now. */
      document.querySelectorAll('.lang-code').forEach(function (el) { el.textContent = chosen.slice(0, 2).toUpperCase(); });
      document.querySelectorAll('.lang-panel a, .foot-lang a').forEach(function (a) {
        var mine = a.lang === html.lang || (a.closest('.foot-lang') && a.lang.slice(0, 2) === chosen.slice(0, 2));
        if (mine) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
      });
    }

    /* Same rule as DeeplinkBusiness.resolve: empty segments dropped, first matching route wins. A
       webless route, or a route without its required parameters, is a link nobody can share. */
    var path = location.pathname.replace(/\/{2,}/g, '/').replace(/\/+$/, '');
    var params = new URLSearchParams(location.search);
    var route = null;
    for (var k = 0; k < S.router.length && !route; k++) {
      var m = new RegExp(S.router[k].re).exec(path);
      if (m) route = { r: S.router[k], m: m };
    }
    var known = !!route && route.r.web && (route.r.requires.every(function (name) { return (route.m.groups && route.m.groups[name]) || params.get(name); })
      /* A shared link carries only its code (`/entry?code=`): the app resolves it (`DeeplinkBusiness.shared`). */
      || (!!route.r.code && !!params.get('code')));
    if (known) {
      var action = route.r.action;
      if (action === 'user') { document.getElementById('shared-title').innerHTML = document.getElementById('t-profile').innerHTML; }
      if (action !== 'entry' && action !== 'user') {
        document.getElementById('shared-title').innerHTML = document.getElementById('t-open').innerHTML;
        document.getElementById('shared-sub').innerHTML = document.getElementById('t-opensub').innerHTML;
      }
      if (action !== 'entry') {
        document.getElementById('hint-mobile').innerHTML = document.getElementById('t-hint').innerHTML;
      }
      /* The link of a friend's code (`/referral?code=`): whoever has no SofIA yet types the code when creating
         the account, so the page shows it, to copy, and says where it goes; the same words on any device. */
      var referral = action === 'referral-code' ? String(params.get('code') || '').toUpperCase().replace(/[^0-9A-Z-]/g, '').slice(0, 14) : '';
      if (referral) {
        document.getElementById('shared-title').innerHTML = document.getElementById('t-referral').innerHTML;
        document.getElementById('shared-sub').innerHTML = document.getElementById('t-referralsub').innerHTML;
        document.getElementById('referral-code').textContent = referral;
        document.getElementById('shared-code').hidden = false;
        document.getElementById('hint-mobile').innerHTML = document.getElementById('t-referralhint').innerHTML;
        document.getElementById('hint-desktop').innerHTML = document.getElementById('t-referralhint').innerHTML;
      }
      document.getElementById('shared').hidden = false;
      document.getElementById('notfound').hidden = true;
      var ua = navigator.userAgent;
      var android = /Android/i.test(ua);
      var ios = /iPhone|iPad|iPod/i.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
      var deep = path.slice(1) + location.search;  /* sofia://<path>?<query>: the app reads the same paths */
      var open = document.getElementById('open-app');
      /* A password recovery link carries a one-use token: whatever this page links to next
         is not told where it came from. */
      if (action === 'recovery') {
        var nr = document.createElement('meta'); nr.name = 'referrer'; nr.content = 'no-referrer';
        document.head.appendChild(nr);
      }
      if (android) {
        /* With `package` and no fallback, Chrome sends whoever lacks the app to its Play listing. */
        open.href = 'intent://' + deep + '#Intent;scheme=sofia;package=' + S.androidPackage + ';end';
        open.hidden = false;
      } else if (ios && (action === 'recovery' || referral)) {
        /* On an iPhone this page only shows when the universal link did not open the app: a mail or chat
           app's own browser, mostly. The custom scheme opens it from there (`sofia://recovery?id=`,
           `sofia://referral?code=`). */
        open.href = 'sofia://' + deep;
        open.hidden = false;
      } else if (!ios) {
        document.getElementById('hint-mobile').hidden = true;
        document.getElementById('handoff').hidden = false;
        /* The computer hands the link to the phone as a QR code, drawn here (qr.js). A recovery link carries a
           one-use token, so it is never shown. */
        var qr = action === 'recovery' || !window.SofiaQR ? null : window.SofiaQR.path(location.href);
        if (qr) {
          var pic = document.getElementById('shared-qr'), dots = document.createElementNS('http://www.w3.org/2000/svg', 'path');
          pic.setAttribute('viewBox', '0 0 ' + qr.size + ' ' + qr.size); pic.setAttribute('shape-rendering', 'crispEdges');
          dots.setAttribute('d', qr.d); dots.setAttribute('fill', '#0D114F');
          pic.appendChild(dots); pic.removeAttribute('hidden');
        }
      }
      document.title = (document.querySelector('#shared h1') || {}).textContent || document.title;
    } else {
      document.title = ((document.querySelector('#notfound h1') || {}).textContent || '') + ' · SofIA';
    }
  }

  /* ---------- carousels ---------- */
  function cards(track) { return Array.prototype.slice.call(track.children); }
  function step(track) { var c = cards(track); return c.length > 1 ? c[1].offsetLeft - c[0].offsetLeft : track.clientWidth; }
  function update(track) {
    var max = track.scrollWidth - track.clientWidth - 2;
    document.querySelectorAll('.ctrl[data-for="' + track.id + '"] button').forEach(function (b) {
      b.disabled = (+b.dataset.dir < 0 && track.scrollLeft <= 2) || (+b.dataset.dir > 0 && track.scrollLeft >= max);
    });
    var dots = document.querySelector('.dots[data-for="' + track.id + '"]');
    if (!dots || !track.clientWidth) return;
    var s = Math.max(1, step(track));
    var visible = Math.max(1, Math.round(track.clientWidth / s));
    var pages = Math.max(1, cards(track).length - visible + 1);
    if (dots.children.length !== pages) {
      dots.innerHTML = '';
      for (var i = 0; i < pages; i++) {
        var d = document.createElement('button'); d.type = 'button'; d.setAttribute('aria-label', (S.words ? S.words.card : 'Ir a la tarjeta') + ' ' + (i + 1));
        (function (n) { d.addEventListener('click', function () { track.scrollTo({ left: n * step(track), behavior: 'smooth' }); }); })(i);
        dots.appendChild(d);
      }
    }
    var at = Math.min(pages - 1, Math.round(track.scrollLeft / s));
    if (track.scrollLeft >= max) at = pages - 1;
    Array.prototype.forEach.call(dots.children, function (d, i) { d.setAttribute('aria-current', i === at ? 'true' : 'false'); });
  }
  document.querySelectorAll('.track').forEach(function (track) {
    if (S.words) track.setAttribute('aria-roledescription', S.words.carousel);
    var raf; track.addEventListener('scroll', function () { cancelAnimationFrame(raf); raf = requestAnimationFrame(function () { update(track); }); }, { passive: true });
    track.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') { e.preventDefault(); track.scrollBy({ left: (e.key === 'ArrowRight' ? 1 : -1) * step(track), behavior: 'smooth' }); }
    });
    var down = false, sx = 0, sl = 0, moved = false;
    track.addEventListener('pointerdown', function (e) { if (e.pointerType !== 'mouse') return; down = true; moved = false; sx = e.clientX; sl = track.scrollLeft; track.style.scrollSnapType = 'none'; });
    window.addEventListener('pointermove', function (e) { if (!down) return; var dx = e.clientX - sx; if (Math.abs(dx) > 4) moved = true; track.scrollLeft = sl - dx; });
    window.addEventListener('pointerup', function () { if (!down) return; down = false; track.style.scrollSnapType = ''; var s = step(track); track.scrollTo({ left: Math.round(track.scrollLeft / s) * s, behavior: 'smooth' }); });
    track.addEventListener('click', function (e) { if (moved) { e.preventDefault(); e.stopPropagation(); } }, true);
    update(track);
  });
  document.querySelectorAll('.ctrl button').forEach(function (b) {
    b.addEventListener('click', function () { var tr = document.getElementById(b.parentNode.dataset.for); tr.scrollBy({ left: +b.dataset.dir * step(tr), behavior: 'smooth' }); });
  });
  window.addEventListener('resize', function () { document.querySelectorAll('.track').forEach(update); });

  /* ---------- tabs: write / talk / remember ---------- */
  var tabs = Array.prototype.slice.call(document.querySelectorAll('.seg [role="tab"]'));
  function select(btn) {
    tabs.forEach(function (b) {
      var on = b === btn; b.setAttribute('aria-selected', on); b.tabIndex = on ? 0 : -1;
      document.getElementById(b.getAttribute('aria-controls')).hidden = !on;
    });
  }
  tabs.forEach(function (b, i) {
    b.addEventListener('click', function () { select(b); });
    b.addEventListener('keydown', function (e) {
      var d = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0;
      if (!d) return; e.preventDefault(); var n = tabs[(i + d + tabs.length) % tabs.length]; select(n); n.focus();
    });
  });

  /* ---------- audience picker ---------- */
  var chip = document.getElementById('aud-chip');
  if (chip && S.aud) {
    var ICON = ['i-lock', 'i-heart-users', 'i-users', 'i-world'], PEOPLE = [1, 3, 4, 4];
    var av = document.getElementById('aud-avatars'), txt = document.getElementById('aud-text');
    document.querySelectorAll('[data-aud]').forEach(function (b) {
      b.addEventListener('click', function () {
        var n = +b.dataset.aud, a = S.aud[n];
        document.querySelectorAll('[data-aud]').forEach(function (x) { x.setAttribute('aria-pressed', x === b); });
        chip.querySelector('use').setAttribute('href', '#' + ICON[n]);
        chip.querySelector('span').innerHTML = a.chip;
        av.innerHTML = new Array(PEOPLE[n] + 1).join('<i></i>') + '<em>' + a.who + '</em>';
        txt.innerHTML = a.text;
      });
    });
  }

  /* ---------- copy ---------- */
  document.querySelectorAll('[data-copy]').forEach(function (b) {
    var said = document.createElement('span'); said.className = 'sr-only'; said.setAttribute('role', 'status'); b.after(said);
    var timer = 0, label = '';
    b.addEventListener('click', function () {
      var el = document.getElementById(b.getAttribute('data-copy')), word = document.getElementById('copied');
      var done = function () {
        var text = word ? word.textContent : '✓';
        if (!timer) label = b.innerHTML; else clearTimeout(timer);
        b.textContent = text; said.textContent = text;
        timer = setTimeout(function () { b.innerHTML = label; said.textContent = ''; timer = 0; }, 2000);
      };
      var sel = function () { var r = document.createRange(); r.selectNodeContents(el); var s = getSelection(); s.removeAllRanges(); s.addRange(r); };
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(el.textContent).then(done, sel); else sel();
    });
  });

  /* ---------- help: the filters over the questions (they ship hidden: without this script every question shows) ---------- */
  var filters = document.getElementById('filters'), showAll = function () {};
  if (filters) {
    var tabs = [].slice.call(filters.querySelectorAll('[data-filter]')), questions = [].slice.call(document.querySelectorAll('[data-group]'));
    var filter = function (group) {
      var n = 0;
      tabs.forEach(function (t) { t.setAttribute('aria-pressed', String(t.getAttribute('data-filter') === group)); });
      questions.forEach(function (q) { q.hidden = !!group && q.getAttribute('data-group') !== group; if (!q.hidden) n++; });
      document.getElementById('filters-status').textContent = document.getElementById('filters-shown').textContent.replace('{n}', n);
    };
    tabs.forEach(function (t) { t.addEventListener('click', function () { filter(t.getAttribute('data-filter')); }); });
    showAll = function () { filter(''); };
    filters.hidden = false;
  }

  /* ---------- a link to a section by the name it had before (data-was) lands on it ---------- */
  var renamedTarget = function () {
    var id = decodeURIComponent(location.hash.slice(1));
    if (!id || document.getElementById(id) || !/^[a-z0-9-]+$/.test(id)) return;
    var el = document.querySelector('[data-was~="' + id + '"]');
    if (el && el.id) { history.replaceState(null, '', '#' + el.id); el.scrollIntoView(); }
  };
  window.addEventListener('hashchange', renamedTarget);
  renamedTarget();

  /* ---------- a link to a closed <details> opens it, and brings it back if a filter hides it ---------- */
  var openTarget = function () {
    var id = decodeURIComponent(location.hash.slice(1)), el = id && document.getElementById(id);
    if (!el || el.tagName !== 'DETAILS' || (el.open && !el.hidden)) return;
    if (el.hidden) showAll();
    el.open = true; el.scrollIntoView();
  };
  window.addEventListener('hashchange', openTarget);
  openTarget();

  /* ---------- menus close when a link inside is followed ---------- */
  document.querySelectorAll('details.menu a, details.lang a').forEach(function (a) {
    a.addEventListener('click', function () { var d = a.closest('details'); if (d) d.open = false; });
  });
  /* ---------- contents of a document: the section being read ---------- */
  var toc = [].slice.call(document.querySelectorAll('.toc a[href^="#"]')).map(function (a) {
    return { a: a, el: document.getElementById(decodeURIComponent(a.getAttribute('href').slice(1))) };
  }).filter(function (t) { return t.el; });
  if (toc.length) {
    var spying = false;
    var spy = function () {
      spying = false;
      var now = toc[0];
      toc.forEach(function (t) { if (t.el.getBoundingClientRect().top <= 140) now = t; });
      toc.forEach(function (t) { if (t === now) t.a.setAttribute('aria-current', 'location'); else t.a.removeAttribute('aria-current'); });
    };
    window.addEventListener('scroll', function () { if (!spying) { spying = true; requestAnimationFrame(spy); } }, { passive: true });
    spy();
  }

  /* ---------- /documents: which version is in force, decided with today's date ---------- */
  (function () {
    var docs = window.SOFIA && window.SOFIA.documents;
    if (!docs) return;
    var now = Date.now(), byDoc = {};
    var months = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'];
    var short = function (at) { var d = new Date(at); return d.getDate() + ' ' + months[d.getMonth()].slice(0, 3) + ' ' + d.getFullYear(); };
    var long = function (at) { var d = new Date(at); return d.getDate() + ' de ' + months[d.getMonth()] + ' de ' + d.getFullYear(); };
    var last = null, upcoming = null;
    docs.forEach(function (d) {
      var current = null, next = null;
      d.versions.forEach(function (v) { if (v.at <= now) current = v; else if (!next) next = v; });
      byDoc[d.doc] = { current: current, next: next };
      if (current && (!last || current.at > last)) last = current.at;
      if (next && (!upcoming || next.at < upcoming)) upcoming = next.at;
    });
    var state = function (doc, version) {
      var s = byDoc[doc]; if (!s) return null;
      if (s.current && s.current.v === version) return 'current';
      return s.current && version < s.current.v ? 'old' : 'next';
    };
    document.querySelectorAll('[data-doc][data-version]').forEach(function (el) {
      el.dataset.state = state(el.dataset.doc, +el.dataset.version);
    });
    // `data-when` lists the states an element belongs to; `data-when-default` is what shows without JavaScript.
    document.querySelectorAll('[data-when]').forEach(function (el) {
      var owner = el.closest('[data-version]');
      if (owner && el.dataset.when.split(' ').indexOf(owner.dataset.state) >= 0) el.hidden = false;
    });
    document.querySelectorAll('[data-when-default]').forEach(function (el) { el.hidden = true; });
    document.querySelectorAll('[data-doc-chip]').forEach(function (el) {
      var v = byDoc[el.dataset.doc] && byDoc[el.dataset.doc][el.dataset.docChip];
      if (!v) return;
      el.textContent = (el.dataset.docChip === 'current' ? 'Vigente · ' : 'Anunciada · ') + short(v.at);
      el.hidden = false;
    });
    document.querySelectorAll('[data-doc-link]').forEach(function (el) {
      var v = byDoc[el.dataset.doc] && byDoc[el.dataset.doc][el.dataset.docLink];
      if (!v) return;
      el.href = v.url;
      el.hidden = false;
    });
    document.querySelectorAll('[data-docs-date]').forEach(function (el) {
      var at = el.dataset.docsDate === 'last' ? last : upcoming;
      if (!at) return;
      el.querySelector('b').textContent = long(at);
      el.hidden = false;
    });
    // The version picker closes like a menu: a click outside it or Escape.
    var pickers = document.querySelectorAll('.doc-version details.ver');
    if (pickers.length) {
      document.addEventListener('click', function (ev) {
        pickers.forEach(function (d) { if (d.open && !d.contains(ev.target)) d.open = false; });
      });
      document.addEventListener('keydown', function (ev) {
        if (ev.key !== 'Escape') return;
        pickers.forEach(function (d) { if (d.open) { d.open = false; d.querySelector('summary').focus(); } });
      });
    }
    var open = document.querySelector('[data-doc-open]');
    if (open) {
      var s = byDoc[open.dataset.docOpen], target = s && (s.next || s.current);
      if (target) location.replace(target.url);
    }
  })();
})();
