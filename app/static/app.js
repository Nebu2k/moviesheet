'use strict';

// MovieSheet page. Talks to the JSON API of app/server.py; no framework.
// Every text comes from lang/<code>.js through t().
(() => {
  const POSTER = 'https://image.tmdb.org/t/p/w185';
  const POSTER_BIG = 'https://image.tmdb.org/t/p/w342';
  const LOGO = 'https://image.tmdb.org/t/p/w92';
  const TABS = ['watched', 'watchlist', 'recommendations', 'catchup'];
  // Bookmarks from when the tabs had German names.
  const OLD_TABS = { gesehen: 'watched', merkliste: 'watchlist', empfehlungen: 'recommendations', nachtragen: 'catchup' };

  const WHO_KEY = 'moviesheet.who';
  const KIND_KEY = 'moviesheet.kind';
  const LANG_KEY = 'moviesheet.lang';
  const KINDS = ['all', 'film', 'serie'];
  const PERSON_TONES = 8;
  // Dated evenings a year needs before the review opens with it.
  const REVIEW_MIN = 10;
  // Where the page was before the login, for the way back.
  const BACK_KEY = 'moviesheet.back';
  const state = { tab: 'watched', who: [], kind: 'all', q: '', info: null, welcome: false };

  // ---------- language ----------

  const LANGS = window.MOVIESHEET_LANGUAGES || [];
  const FALLBACK = LANGS.find((l) => l.code === 'en') || LANGS[0] || { code: 'en', locale: 'en', t: {} };
  let lang = FALLBACK;
  let fmt = {};

  const t = (key, ...args) => {
    const v = key in lang.t ? lang.t[key] : FALLBACK.t[key];
    return typeof v === 'function' ? v(...args) : v ?? key;
  };
  const keys = () => lang.keys || FALLBACK.keys;

  // Each device remembers its own choices; private mode remembers nothing.
  const store = {
    get: (k) => { try { return localStorage.getItem(k); } catch { return null; } },
    set: (k, v) => { try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch { /* not remembered */ } },
  };
  // Choices saved under the old name Filmregal.
  for (const key of [WHO_KEY, KIND_KEY, LANG_KEY]) {
    const old = store.get(key.replace('moviesheet.', 'filmregal.'));
    if (old != null && store.get(key) == null) store.set(key, old);
  }

  const browserTags = () => (navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || '']);
  const base = (tag) => String(tag).toLowerCase().split('-')[0];

  // The first browser language there is a translation for, else English.
  function browserLanguage() {
    for (const tag of browserTags()) {
      const l = LANGS.find((x) => x.code === base(tag));
      if (l) return l;
    }
    return FALLBACK;
  }

  // The one chosen in the settings, else the browser's. Dates and numbers
  // follow the browser's variant of it (en-US, de-AT) where it has one.
  function useLanguage() {
    const saved = store.get(LANG_KEY);
    lang = LANGS.find((l) => l.code === saved) || browserLanguage();
    const locale = browserTags().find((x) => base(x) === lang.code && x.includes('-')) || lang.locale;
    fmt = {
      locale,
      day: new Intl.DateTimeFormat(locale, { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' }),
      num: new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }),
      rating: new Intl.NumberFormat(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 }),
      list: new Intl.ListFormat(locale, { type: 'conjunction' }),
    };
    document.documentElement.lang = lang.code;
    for (const el of document.querySelectorAll('[data-t]')) el.textContent = t(el.dataset.t);
    for (const el of document.querySelectorAll('[data-t-label]')) {
      el.setAttribute('aria-label', t(el.dataset.tLabel));
      if (el.tagName === 'BUTTON') el.title = t(el.dataset.tLabel);
    }
    for (const el of document.querySelectorAll('[data-t-placeholder]')) el.placeholder = t(el.dataset.tPlaceholder);
  }

  // ---------- helpers ----------

  const $ = (id) => document.getElementById(id);

  function h(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === 'class') node.className = v;
      else if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v === true ? '' : v);
    }
    for (const c of children.flat()) {
      if (c == null || c === false) continue;
      node.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return node;
  }

  class SignedOut extends Error {}

  // The way in instead of the shelf: nobody is signed in, or no longer.
  function showLogin(url) {
    renders += 1;
    document.body.classList.add('signed-out');
    for (const d of document.querySelectorAll('dialog[open]')) d.close();
    $('view').replaceChildren(h('section', { class: 'welcome' },
      h('h2', {}, t('login_title')), h('p', {}, t('login_text')),
      h('p', {}, h('a', { class: 'button primary', href: url, onclick: () => {
        try { sessionStorage.setItem(BACK_KEY, location.hash); } catch { /* starts at the first tab */ }
      } }, t('login_button')))));
  }

  async function api(method, path, body) {
    const headers = { 'Accept-Language': lang.code };
    if (body) headers['Content-Type'] = 'application/json';
    const res = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401 && data.login) {
      showLogin(data.login);
      throw new SignedOut(data.error);
    }
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  const fmtDay = (iso) => (iso ? fmt.day.format(new Date(`${iso}T00:00:00Z`)) : t('no_date'));
  const num = (v) => fmt.num.format(v);
  const isoDay = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  const today = () => isoDay(new Date());
  const yesterday = () => { const d = new Date(); d.setDate(d.getDate() - 1); return isoDay(d); };
  const regionName = (code) => { try { return new Intl.DisplayNames([fmt.locale], { type: 'region' }).of(code); } catch { return code; } };

  // People: hidden ones keep their entries but drop out of filters and pickers.
  const people = () => state.info.people;
  const names = () => people().filter((p) => !p.hidden).map((p) => p.name);
  const tone = (n) => { const p = people().find((x) => x.name === n); return p ? `pc-${(p.id - 1) % PERSON_TONES}` : 'pc-x'; };
  const abbr = (n) => n.slice(0, 1).toUpperCase() + n.slice(1, 2);
  // "Together" when everyone was there, otherwise the names.
  const groupName = (list) => (list.length > 1 && names().every((n) => list.includes(n)) ? t('together') : list.join(' + '));
  const joinNames = (list) => fmt.list.format(list);
  // The highest age rating set for a person in the settings, '' for all.
  const limitOf = (name) => people().find((p) => p.name === name)?.max_rating || '';
  const seenBy = (m) => {
    const out = [];
    for (const v of m.viewings) for (const n of v.present) if (!out.includes(n)) out.push(n);
    for (const r of m.ratings) if (!out.includes(r.person)) out.push(r.person);
    return out;
  };
  // [1, 2, 3, 5] -> "1–3, 5"
  const ranges = (nums) => nums.reduce((acc, n) => {
    const last = acc[acc.length - 1];
    if (last && last[1] === n - 1) last[1] = n; else acc.push([n, n]);
    return acc;
  }, []).map(([a, b]) => (a === b ? `${a}` : `${a}–${b}`)).join(', ');
  const seasonsSeen = (list) => t('seasons_seen', list.length, ranges(list));
  const newSeasons = ([a, b]) => t('new_seasons', a, b);
  const seriesLine = (m) => [m.seasons ? `${t('serie')} · ${t('season_count', m.seasons)}` : t('serie'),
    t('status')[m.series_status] || m.series_status].filter(Boolean).join(' · ');
  const initials = (title) => title.replace(/^(Der|Die|Das|The)\s+/i, '').slice(0, 1).toUpperCase();
  const normTitle = (s) => s.normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase().replace(/[^a-z0-9]/g, '');
  const titleText = (m) => `${m.title}${m.year ? ` (${m.year})` : ''}`;

  // Ten points as five stars with halves, and a text for screen readers.
  function stars(points) {
    const full = Math.floor(points / 2);
    const half = points % 2;
    return h('span', { class: 'stars', role: 'img', 'aria-label': t('stars_label', num(points / 2)) },
      h('span', { 'aria-hidden': 'true' }, '★'.repeat(full) + (half ? '½' : '')),
      h('span', { class: 'off', 'aria-hidden': 'true' }, '★'.repeat(5 - full - half)));
  }

  function poster(m, size) {
    return m.poster_path
      ? h('img', { class: `poster ${size || ''}`, src: POSTER + m.poster_path, alt: '', loading: 'lazy' })
      : h('div', { class: `poster placeholder ${size || ''}`, 'aria-hidden': 'true' }, initials(m.title));
  }

  function message(text, kind) {
    return h('p', { class: `note ${kind || ''}` }, text);
  }

  function avatar(n) {
    return h('span', { class: `avatar ${tone(n)}`, 'aria-hidden': 'true', title: n }, abbr(n));
  }

  function avatars(list, label) {
    const text = label || joinNames(list);
    return h('span', { class: 'avatars', role: 'img', 'aria-label': text, title: text }, list.map(avatar));
  }

  // One toggle pill per visible person. locked: shown as on and not
  // changeable; marks: a small note in the pill ("↻" for seen).
  function picker({ label, selected = [], locked = [], marks = {}, onToggle }) {
    const chosen = new Set(selected.filter((n) => !locked.includes(n)));
    const box = h('div', { class: 'pills', role: 'group', 'aria-label': label });
    for (const n of names()) {
      const lock = locked.includes(n);
      const btn = h('button', { type: 'button', class: `pill ${tone(n)}`, 'aria-pressed': String(lock || chosen.has(n)), disabled: lock,
        title: lock ? t('already_on', n) : null,
        onclick: () => {
          const on = !chosen.has(n);
          if (on) chosen.add(n); else chosen.delete(n);
          btn.setAttribute('aria-pressed', String(on));
          if (onToggle) onToggle(n, on);
        } },
      avatar(n), h('span', {}, n), marks[n] ? h('span', { class: 'mark', title: marks[n] === '▸' ? t('mark_started') : t('mark_seen') }, marks[n]) : null);
      box.append(btn);
    }
    box.chosen = () => names().filter((n) => chosen.has(n));
    return box;
  }

  // ---------- filters and tabs ----------

  function buildFilters() {
    state.who = state.who.filter((n) => names().includes(n));
    $('kind-filter').replaceChildren(h('legend', {}, t('what')), ...KINDS.map((k) =>
      h('label', {}, h('input', { type: 'radio', name: 'kind', value: k, checked: state.kind === k }), h('span', {}, t(`kind_${k}`)))));
    const pk = picker({ label: t('who'), selected: state.who, onToggle: () => {
      state.who = pk.chosen();
      store.set(WHO_KEY, JSON.stringify(state.who));
      render();
    } });
    $('who-filter').replaceChildren(pk);
  }

  function renderFilters() {
    $('who-hint').textContent = whoHint();
    $('search-field').hidden = ['recommendations', 'catchup'].includes(state.tab);
    for (const a of document.querySelectorAll('[data-tab]')) {
      if (a.dataset.tab !== state.tab) { a.removeAttribute('aria-current'); continue; }
      a.setAttribute('aria-current', 'page');
      // Narrow phones scroll the tab bar: keep the current tab in view.
      const nav = a.parentElement.getBoundingClientRect(), r = a.getBoundingClientRect();
      if (r.right > nav.right) a.parentElement.scrollLeft += r.right - nav.right;
      else if (r.left < nav.left) a.parentElement.scrollLeft -= nav.left - r.left;
    }
  }

  const searching = () => state.q && ['watched', 'watchlist'].includes(state.tab);

  // What the selection means on this tab, in one sentence.
  function whoHint() {
    const w = state.who;
    const n = joinNames(w);
    if (searching()) return !w.length ? t('hint_search_all') : t('hint_search_who', n, w.length);
    if (state.tab === 'watched') {
      return !w.length ? t('hint_watched_all') : w.length === 1 ? t('hint_watched_one', n) : t('hint_watched_group', n, w.length);
    }
    if (state.tab === 'catchup') return w.length === 1 ? t('hint_catchup_one', n) : t('hint_catchup_only_one');
    if (state.tab === 'watchlist') {
      return !w.length ? t('hint_watchlist_all') : w.length === 1 ? t('hint_watchlist_one', n) : t('hint_watchlist_group', n, w.length);
    }
    const target = w.length ? w : names();
    return target.length === 1 ? t('hint_recs_one', joinNames(target)) : t('hint_recs_group', joinNames(target));
  }

  // Lists load asynchronously: only the newest render may fill the view.
  let renders = 0;
  const outdated = (seq) => seq !== renders;

  function render() {
    if (document.body.classList.contains('signed-out')) return;
    const seq = ++renders;
    const asking = !state.welcome && state.info.login?.ask;
    $('filters').hidden = $('who-hint').hidden = state.welcome || asking;
    if (state.welcome) renderWelcome();
    else if (asking) renderWhoAmI();
    else {
      renderFilters();
      if (state.tab === 'recommendations') renderRecommendations(seq);
      else if (state.tab === 'catchup') renderCatchup();
      else if (searching()) renderSearch(seq);
      else renderList(seq);
    }
  }

  // ---------- first start ----------

  function renderWelcome() {
    const go = h('button', { type: 'button', class: 'primary', disabled: !names().length, onclick: () => {
      state.welcome = false;
      buildFilters();
      render();
    } }, t('welcome_start'));
    $('view').replaceChildren(h('section', { class: 'welcome' },
      h('h2', {}, t('welcome_title')), h('p', {}, t('welcome_text')),
      peopleEditor(renderWelcome), h('div', { class: 'actions' }, go)));
  }

  // Asked once per account: which person on the shelf it is.
  function renderWhoAmI() {
    const err = h('p', { class: 'error', role: 'alert' });
    const choose = async (person) => {
      try {
        state.info = await api('PUT', '/api/account', { person });
        if (person) {
          state.who = [person];
          store.set(WHO_KEY, JSON.stringify(state.who));
        }
        buildFilters();
        render();
      } catch (e) { err.textContent = e.message; }
    };
    $('view').replaceChildren(h('section', { class: 'welcome' },
      h('h2', {}, t('whoami_title')), h('p', {}, t('whoami_text')),
      h('div', { class: 'pills' },
        names().map((n) => h('button', { type: 'button', class: `pill ${tone(n)}`, onclick: () => choose(n) }, avatar(n), n)),
        h('button', { type: 'button', class: 'pill', onclick: () => choose(null) }, t('whoami_nobody'))),
      err));
  }

  // ---------- lists ----------

  async function renderList(seq) {
    const view = $('view');
    const status = state.tab === 'watched' ? 'watched' : 'watchlist';
    const params = new URLSearchParams({ status, who: state.who.join(','), kind: state.kind });
    const { items } = await api('GET', `/api/movies?${params}`);
    if (outdated(seq)) return;
    if (!items.length) {
      view.replaceChildren(message(status === 'watched' ? t('empty_watched') : t('empty_watchlist')));
      return;
    }
    const year = status === 'watched' ? reviewYear() : null;
    view.replaceChildren(
      year ? h('button', { type: 'button', class: 'review-teaser', onclick: () => openReview(year) },
        h('strong', {}, t('review_year', year)), h('span', { class: 'muted small' }, t('review_teaser'))) : '',
      h('ul', { class: 'cards' }, items.map((m) => h('li', {}, card(m, status)))));
  }

  // The search covers both lists, grouped, each card with its status.
  async function renderSearch(seq) {
    const view = $('view');
    const params = new URLSearchParams({ status: 'all', who: state.who.join(','), kind: state.kind, q: state.q });
    const { items } = await api('GET', `/api/movies?${params}`);
    if (outdated(seq)) return;
    const groups = [
      ['seen', t('group_seen'), items.filter((m) => m.seen)],
      ['listed', t('group_listed'), items.filter((m) => m.listed && !m.seen)],
      ['other', t('group_other'), items.filter((m) => !m.seen && !m.listed)],
    ].filter(([, , list]) => list.length);
    if (!groups.length) {
      view.replaceChildren(message(t('search_nothing', state.q)));
      return;
    }
    view.replaceChildren(...groups.map(([key, title, list]) => h('section', { class: `result-group group-${key}` },
      h('h2', { class: 'group-title' }, title, h('span', { class: 'count' }, list.length)),
      h('ul', { class: 'cards' }, list.map((m) => h('li', {}, card(m, 'search')))))));
  }

  function statusTag(m) {
    if (m.seen && m.listed) return h('span', { class: 'tag again' }, t('tag_again'));
    if (m.seen) return h('span', { class: 'tag seen' }, t('tag_seen'));
    if (m.listed) return h('span', { class: 'tag listed' }, t('tag_listed'));
    return h('span', { class: 'tag other' }, t('tag_other'));
  }

  function card(m, status) {
    const rated = Object.entries(m.ratings);
    const search = status === 'search';
    const showWatched = status === 'watched' || (search && m.seen);
    const showWanted = status === 'watchlist' || search;
    const fresh = m.wanted_by.filter((n) => !m.rewatch.includes(n));
    const look = search ? `is-${m.seen ? 'seen' : m.listed ? 'listed' : 'other'}` : '';
    return h('button', { type: 'button', class: `card ${look}`, onclick: () => openMovie(m.id) },
      poster(m),
      h('div', { class: 'card-text' },
        search ? statusTag(m) : null,
        h('h3', {}, m.title, m.year ? h('span', { class: 'year' }, ` (${m.year})`) : null),
        m.kind === 'serie' ? h('p', { class: 'small kind' }, seriesLine(m)) : null,
        m.genres.length ? h('p', { class: 'muted small' }, m.genres.slice(0, 3).join(' · ')) : null,
        m.seen_seasons.length ? h('p', { class: 'small' }, seasonsSeen(m.seen_seasons)) : null,
        showWatched && m.viewings
          ? h('p', { class: 'small' }, m.last_watched ? t('last_watched', fmtDay(m.last_watched)) : t('seen_no_date'),
            m.kind !== 'serie' && m.viewings > 1 ? ` · ${t('times_seen', m.viewings)}` : '')
          : null,
        h('p', { class: 'chips' },
          showWatched ? m.groups_watched.map((g) => h('span', { class: 'chip group' }, avatars(g), groupName(g))) : null,
          showWanted && m.new_seasons ? h('span', { class: 'chip new' }, newSeasons(m.new_seasons)) : null,
          showWanted && fresh.length ? h('span', { class: 'chip people' }, t('wants'), avatars(fresh, t('wants_label', joinNames(fresh)))) : null,
          m.rewatch.length ? h('span', { class: 'chip again', title: t('again_title') },
            t('again_chip'), avatars(m.rewatch, t('again_label', joinNames(m.rewatch)))) : null),
        rated.length ? h('ul', { class: 'mini-ratings' }, rated.map(([p, s]) => h('li', {}, avatar(p), h('span', { class: 'sr-only' }, p), stars(s)))) : null));
  }

  // ---------- recommendations ----------

  // The server sends why a title is up there as data; worded here.
  function reasonText(r) {
    if (r.type === 'new_seasons') return t('reason_new_seasons', r.first, r.last);
    if (r.type === 'wants' || r.type === 'again') return t(`reason_${r.type}`, joinNames(r.names), r.names.length);
    if (r.type === 'tmdb') return t('reason_tmdb', fmt.rating.format(r.rating));
    if (r.type === 'genre_liked' || r.type === 'genre_disliked') return t(`reason_${r.type}`, r.genre);
    return t(`reason_${r.type}`);
  }

  // The group that sees all ages in suggestions despite an age limit, until
  // the page reloads.
  let allAgesFor = null;

  async function renderRecommendations(seq) {
    const view = $('view');
    const group = state.who.join(',');
    const params = { who: group, kind: state.kind, ...(allAgesFor === group ? { all_ages: '1' } : {}) };
    const data = await api('GET', `/api/recommendations?${new URLSearchParams(params)}`);
    if (outdated(seq)) return;
    const name = groupName(data.who);
    const parts = [h('p', { class: 'muted' },
      data.average != null ? t('recs_average', name, num(data.average)) : t('recs_no_ratings', name), t('recs_order'))];
    // Undecided: one of the first five, at random.
    const top = data.items.slice(0, 5);
    if (top.length > 1) {
      parts.push(h('p', {}, h('button', { type: 'button', title: t('surprise_title'),
        onclick: () => openMovie(top[Math.floor(Math.random() * top.length)].id) }, t('surprise_me'))));
    }
    const lim = data.age_limit;
    if (lim) {
      const label = ageLabel(lim.rating);
      parts.push(h('p', { class: 'small muted' },
        lim.lifted ? t('recs_all_ages', label, joinNames(lim.names)) : t('recs_age_limit', label, joinNames(lim.names), data.age_hidden), ' ',
        h('button', { type: 'button', class: 'linkish small', onclick: () => { allAgesFor = lim.lifted ? null : group; render(); } },
          lim.lifted ? t('only_up_to', label) : t('show_all_ages'))));
    }
    const likes = Object.entries(data.affinity).filter(([, v]) => Math.abs(v) >= 0.1);
    if (likes.length) {
      parts.push(h('p', { class: 'chips' }, likes.slice(0, 6).map(([g, v]) =>
        h('span', { class: `chip ${v > 0 ? 'up' : 'down'}` }, `${g} ${v > 0 ? '▲' : '▼'}`))));
    }
    parts.push(data.items.length
      ? h('ol', { class: 'recs' }, data.items.map((m) => h('li', {},
        h('button', { type: 'button', class: 'rec', onclick: () => openMovie(m.id) }, poster(m, 'small'),
          h('div', {}, h('h3', {}, m.title, m.year ? h('span', { class: 'year' }, ` (${m.year})`) : null,
            m.kind === 'serie' ? h('span', { class: 'badge' }, t('serie')) : null, ageBadge(m.fsk)),
            h('p', { class: 'small muted' }, m.reasons.map(reasonText).join(' · ') || t('no_reasons')),
            m.no_interest.length ? h('p', { class: 'chips' }, h('span', { class: 'chip down' }, t('no_interest_chip'),
              avatars(m.no_interest, t('no_interest_label', joinNames(m.no_interest))))) : null,
            offerRow(m)))))
      )
      : message(t('recs_empty')));
    view.replaceChildren(...parts);
  }

  // The age rating of the region; in Germany the FSK in its colours, and
  // "FSK ?" when TMDB has none (never shown as "0").
  const fskRegion = () => state.info.region === 'DE';
  const ageLabel = (r) => (fskRegion() ? `FSK ${r}` : r);
  function ageBadge(r) {
    if (r == null) return null;  // not looked up (yet)
    const known = fskRegion() ? ['0', '6', '12', '16', '18'].includes(r) : Boolean(r);
    if (!known && !fskRegion()) return null;
    return h('span', { class: `fsk fsk-${fskRegion() && known ? r : 'x'}`, title: known ? `${t('age_rating')}: ${ageLabel(r)}` : t('age_unknown') },
      known ? ageLabel(r) : 'FSK ?');
  }

  function providerBadge(p, note, mine) {
    return h('span', { class: `provider ${mine ? 'mine' : ''}`, title: mine ? t('yours', p.name) : p.name },
      p.logo ? h('img', { src: LOGO + p.logo, alt: '', loading: 'lazy' }) : null, p.name, note ? h('span', { class: 'muted' }, ` ${note}`) : null);
  }

  // Streams on their own services, else where to rent or buy it.
  function offerRow(m) {
    const row = m.providers.map((p) => providerBadge(p, p.free ? t('free') : null));
    if (m.shop) {
      const rent = m.shop.rent.length > 0;
      const list = rent ? m.shop.rent : m.shop.buy;
      const verb = rent ? t('rent') : t('buy');
      row.push(h('span', { class: 'provider shop', title: t('shop_at', verb, list.map((p) => p.name).join(', ')) },
        h('span', { class: 'shop-verb' }, verb),
        list.slice(0, 3).map((p, i) => (p.logo ? h('img', { src: LOGO + p.logo, alt: p.name, loading: 'lazy' }) : `${i ? ',' : ''} ${p.name}`)),
        list.length > 3 ? h('span', { class: 'muted' }, ` +${list.length - 3}`) : null));
    }
    return row.length ? h('p', { class: 'providers-row' }, row) : null;
  }

  // ---------- catching up ----------

  // Well-known titles one after another for one person: stars mean seen
  // and rated, then the next. The queue refills from the server.
  const catchup = { key: '', queue: [], next: 1, loading: null, done: 0, last: null, answered: new Set(), leftOut: [] };
  const itemKey = (it) => `${it.kind}:${it.tmdb_id}`;

  function renderCatchup() {
    const view = $('view');
    if (!state.info.tmdb) { view.replaceChildren(message(t('catchup_needs_tmdb'), 'hint')); return; }
    if (state.who.length !== 1) {
      view.replaceChildren(message(t('catchup_pick_one'), 'hint'));
      return;
    }
    if (catchup.review) { showAnswers(); return; }
    const key = [state.who[0], state.kind, limitOf(state.who[0])].join('|');
    if (key !== catchup.key) Object.assign(catchup, { key, queue: [], next: 1, last: null, done: 0, answered: new Set() });
    showCatchup();
    if (catchup.queue.length < 4) fillCatchup();
  }

  function fillCatchup() {
    if (catchup.loading) return catchup.loading;
    const key = catchup.key;
    catchup.loading = (async () => {
      for (let tries = 0; catchup.next && catchup.queue.length < 6 && tries < (catchup.queue.length ? 4 : 30); tries++) {
        const params = new URLSearchParams({ person: state.who[0], kind: state.kind, page: catchup.next });
        const res = await api('GET', `/api/catchup?${params}`);
        if (catchup.key !== key) return;
        catchup.leftOut = res.left_out || [];
        const queued = new Set(catchup.queue.map(itemKey));
        catchup.queue.push(...res.items.filter((it) => !queued.has(itemKey(it)) && !catchup.answered.has(itemKey(it))));
        catchup.next = res.next;
      }
    })().catch((e) => { catchup.error = e.message; }).finally(() => {
      catchup.loading = null;
      if (state.tab === 'catchup' && catchup.key === key) showCatchup();
    });
    return catchup.loading;
  }

  const lastText = (action, v) => (action === 'rate' ? t('last_rate', num(v / 2)) : t(`last_${action}`));
  // Sent along so the list of answers can name the title.
  const info = (it) => ({ title: it.title, year: it.year || null, poster_path: it.poster_path || null });

  async function answer(action, points) {
    const it = catchup.queue.shift();
    if (!it) return;
    const person = state.who[0];
    catchup.answered.add(itemKey(it));
    showCatchup();
    try {
      const res = await api('POST', '/api/catchup', { person, kind: it.kind, tmdb_id: it.tmdb_id, action, stars: points || null, ...info(it) });
      catchup.done += 1;
      catchup.last = { it, person, undo: res.undo, text: `${it.title}: ${lastText(action, points)}` };
    } catch (e) {
      catchup.answered.delete(itemKey(it));
      catchup.queue.unshift(it);
      alert(e.message);
    }
    if (state.tab === 'catchup') showCatchup();
    if (catchup.queue.length < 4) fillCatchup();
  }

  async function undoCatchup() {
    const last = catchup.last;
    if (!last) return;
    catchup.last = null;
    try {
      await api('POST', '/api/catchup/undo', { person: last.person, undo: last.undo });
      catchup.done -= 1;
      catchup.answered.delete(itemKey(last.it));
      catchup.queue.unshift(last.it);
    } catch (e) { alert(e.message); }
    showCatchup();
  }

  function showCatchup() {
    if (state.tab !== 'catchup' || state.who.length !== 1) return;
    const view = $('view');
    const it = catchup.queue[0];
    const limit = limitOf(state.who[0]);
    const limitHint = limit ? h('button', { type: 'button', class: 'linkish small', title: t('age_limit_change'),
      onclick: () => $('settings-open').click() }, t('only_up_to', ageLabel(limit))) : null;
    const bar = h('div', { class: 'catchup-bar' },
      catchup.done ? h('span', { class: 'small muted' }, t('answers_this_round', catchup.done))
        : h('span', { class: 'small muted keys-hint' }, t('keys_hint', keys())),
      limitHint,
      h('button', { type: 'button', class: 'linkish small', onclick: () => { catchup.review = true; render(); } }, t('my_answers')),
      h('button', { type: 'button', class: 'linkish small', onclick: openNetflix }, t('netflix_import')),
      catchup.last ? h('button', { type: 'button', class: 'linkish small', onclick: undoCatchup, title: t('undo_title') },
        t('undo', catchup.last.text)) : null);
    if (!it) {
      const more = () => { catchup.error = null; fillCatchup(); showCatchup(); };
      view.replaceChildren(bar, catchup.loading ? message(t('loading_titles'))
        : catchup.error ? h('div', {}, message(catchup.error, 'error'), h('button', { type: 'button', onclick: more }, t('try_again')))
          : catchup.next ? h('div', {}, message(t('nothing_new')), h('button', { type: 'button', onclick: more }, t('keep_looking')))
            : message(state.kind === 'serie' && catchup.leftOut.includes('serie') ? t('series_no_age') : t('all_answered')));
      return;
    }
    const others = it.others ? [
      ...Object.entries(it.others.ratings).map(([p, v]) => h('span', { class: 'chip group' }, avatar(p), `${p} ${num(v / 2)} ★`)),
      ...it.others.wanted_by.filter((p) => !(p in it.others.ratings)).map((p) => h('span', { class: 'chip people' }, avatar(p), t('person_wants', p))),
    ] : [];
    const rate = starInput(t('rate_label', it.title), `catchup-${itemKey(it)}`, (v) => answer('rate', v));
    view.replaceChildren(bar, h('article', { class: 'catchup', 'aria-label': titleText(it) },
      it.poster_path ? h('img', { class: 'catchup-poster', src: POSTER_BIG + it.poster_path, alt: '' })
        : h('div', { class: 'catchup-poster placeholder', 'aria-hidden': 'true' }, initials(it.title)),
      h('div', { class: 'catchup-head' },
        h('h2', {}, it.title, it.year ? h('span', { class: 'year' }, ` (${it.year})`) : null,
          h('span', { class: 'badge' }, t(it.kind)), ageBadge(it.fsk)),
        it.genres.length ? h('p', { class: 'muted small' }, it.genres.slice(0, 3).join(' · ')) : null,
        others.length ? h('p', { class: 'chips' }, h('span', { class: 'small muted' }, t('on_shelf')), others) : null),
      h('p', { class: 'small overview' }, it.overview || ''),
      h('div', { class: 'catchup-rate' }, h('span', { class: 'label' }, t('rate_question', it.kind === 'serie')), rate),
      h('div', { class: 'catchup-actions' },
        h('button', { type: 'button', onclick: () => answer('seen') }, t('seen_no_stars')),
        h('button', { type: 'button', class: 'want', onclick: () => answer('want') }, t('want_to_watch')),
        h('button', { type: 'button', onclick: () => answer('skip'), title: t('not_seen_title') }, t('not_seen')),
        h('button', { type: 'button', class: 'nope', onclick: () => answer('no_interest'), title: t('no_interest_title') }, t('no_interest')))));
  }

  // Not seen and no interest: they live nowhere else, so here they can be
  // looked at, changed or forgotten (then catching up asks again).
  async function showAnswers() {
    const view = $('view');
    const person = state.who[0];
    const back = h('div', { class: 'catchup-bar' }, h('button', { type: 'button', class: 'linkish', onclick: () => {
      catchup.review = false;
      catchup.key = '';
      render();
    } }, t('back_to_catchup')));
    if (!view.querySelector('.answers')) view.replaceChildren(back, message(t('loading_answers')));
    let data;
    try {
      data = await api('GET', `/api/catchup/answers?${new URLSearchParams({ person })}`);
    } catch (e) { view.replaceChildren(back, message(e.message, 'error')); return; }
    if (state.tab !== 'catchup' || !catchup.review || state.who[0] !== person) return;
    const change = async (r, action) => {
      try {
        if (action === 'forget') await api('POST', '/api/catchup/undo', { person, undo: { skip: true, kind: r.kind, tmdb_id: r.tmdb_id } });
        else await api('POST', '/api/catchup', { person, kind: r.kind, tmdb_id: r.tmdb_id, action, ...info(r) });
      } catch (e) { alert(e.message); }
      render();
    };
    const btn = (label, onclick, cls) => h('button', { type: 'button', class: cls || null, onclick }, label);
    const row = (r) => h('li', { class: 'answer' },
      poster({ ...r, title: r.title || '?' }, 'tiny'),
      h('div', { class: 'answer-text' },
        h('strong', {}, r.title || `TMDB ${r.tmdb_id}`), r.year ? h('span', { class: 'year' }, ` (${r.year})`) : null,
        h('span', { class: 'badge' }, t(r.kind)),
        h('span', { class: 'small muted' }, r.returns_on ? t('returns_on', fmtDay(r.returns_on)) : t('since', fmtDay(r.added_at.slice(0, 10))))),
      h('div', { class: 'answer-actions' },
        btn(t('want_to_watch'), () => change(r, 'want'), 'want'),
        btn(t('seen'), () => change(r, 'seen')),
        r.reason === 'unseen' ? btn(t('no_interest'), () => change(r, 'no_interest'), 'nope') : btn(t('only_not_seen'), () => change(r, 'skip')),
        btn(t('forget'), () => change(r, 'forget'), 'linkish')));
    const group = (reason, title, hint) => {
      const list = data.items.filter((r) => r.reason === reason);
      return h('section', { class: 'result-group' },
        h('h2', { class: 'group-title' }, title, h('span', { class: 'count' }, list.length)),
        h('p', { class: 'small muted' }, hint),
        list.length ? h('ul', { class: 'answers' }, list.map(row)) : null);
    };
    view.replaceChildren(back,
      group('no_interest', t('no_interest'), t('answers_no_interest_hint')),
      group('unseen', t('not_seen'), t('answers_not_seen_hint', Math.round(data.unseen_days / 30))),
      h('p', { class: 'small muted' }, t('answers_foot')));
  }

  // Keys: 1-5 stars, the others per language (lang/<code>.js).
  function catchupKeys(e) {
    if (state.tab !== 'catchup' || catchup.review || !catchup.queue.length || e.metaKey || e.ctrlKey || e.altKey) return;
    if (document.querySelector('dialog[open]') || ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName) && e.target.type !== 'radio' && e.target.type !== 'checkbox') return;
    const k = keys();
    if (/^[1-5]$/.test(e.key)) answer('rate', Number(e.key) * 2);
    else if (e.key === k.skip) answer('skip');
    else if (e.key === k.no_interest) answer('no_interest');
    else if (e.key === k.want) answer('want');
    else if (e.key === k.seen) answer('seen');
    else if (e.key === k.undo) undoCatchup();
    else return;
    e.preventDefault();
  }

  // ---------- one film ----------

  async function openMovie(id) {
    const dlg = $('movie-dialog');
    const m = await api('GET', `/api/movies/${id}`);
    renderMovie(m);
    if (!dlg.open) dlg.showModal();
  }

  function renderMovie(m) {
    const series = m.kind === 'serie';
    // pending: the changed title, or a promise of it (null: fetch it again).
    const reload = async (pending) => {
      try {
        const fresh = await pending;
        renderMovie(fresh || await api('GET', `/api/movies/${m.id}`));
        render();
      } catch (err) { alert(err.message); }
    };
    $('movie-body').replaceChildren(
      h('div', { class: 'movie-head' }, poster(m, 'large'),
        h('div', {}, h('h2', { id: 'movie-title' }, m.title, m.year ? h('span', { class: 'year' }, ` (${m.year})`) : null, ageBadge(m.fsk)),
          m.genres.length ? h('p', { class: 'muted' }, m.genres.join(' · ')) : null,
          series ? h('p', { class: 'small kind' }, seriesLine(m)) : null,
          m.runtime ? h('p', { class: 'small muted' }, t('minutes', m.runtime, series)) : null,
          m.overview ? h('p', { class: 'small' }, m.overview) : null),
        h('button', { type: 'button', class: 'close', 'aria-label': t('close'), onclick: () => $('movie-dialog').close() }, '×')),
      offersBox(m),
      viewingSection(m, reload),
      h('section', {}, h('h3', {}, t('ratings')),
        h('p', { class: 'small muted' }, t('ratings_hint')),
        ratingRows(m)),
      wantSection(m, reload),
      h('div', { class: 'actions danger-zone' }, h('button', { type: 'button', class: 'danger', onclick: () => removeMovie(m) }, t('delete_title', series))));
  }

  const OFFER_GROUPS = ['abo', 'free', 'rent', 'buy'];

  function offersBox(m) {
    const box = h('div', { class: 'offers' });
    if (!state.info.tmdb || !m.tmdb_id) return box;
    api('GET', `/api/movies/${m.id}/providers`).then(({ offers: o, link, trailer }) => {
      if (!o) return;
      const rows = OFFER_GROUPS.filter((k) => o[k].length).map((k) => h('div', { class: 'offer-row' },
        h('span', { class: 'offer-label' }, t(`offer_${k}`)),
        h('span', { class: 'offer-list' }, o[k].slice(0, 6).map((p) => providerBadge(p, null, p.mine)),
          o[k].length > 6 ? h('span', { class: 'muted small' }, `+${o[k].length - 6}`) : null)));
      const shop = o.rent.length || o.buy.length;
      // Prices only JustWatch has; elsewhere TMDB's page of the offers.
      const more = state.info.price_search ? [state.info.price_search + encodeURIComponent(m.title), t('prices_at')]
        : link ? [link, t('offers_at_tmdb')] : null;
      box.replaceChildren(...(rows.length ? rows : [h('p', { class: 'small muted' }, t('no_service_in', regionName(state.info.region)))]),
        trailer ? h('p', { class: 'small' }, h('a', { href: trailer, target: '_blank', rel: 'noopener noreferrer' }, t('trailer'))) : null,
        h('p', { class: 'small muted' }, t('offers_by'),
          shop && more ? [' · ', h('a', { href: more[0], target: '_blank', rel: 'noopener noreferrer' }, more[1])] : null));
    }).catch(() => {});
    return box;
  }

  function viewingSection(m, reload) {
    const series = m.kind === 'serie';
    // Who was there: those who want to see it, else the filter, else everyone.
    const fromList = m.wanted_by.filter((n) => names().includes(n));
    const there = fromList.length ? fromList : state.who.length ? state.who : names();
    const who = picker({ label: t('who_was_there'), selected: there });
    // Series: the next season these people have not finished yet.
    const done = m.viewings.filter((v) => v.season && there.every((n) => v.present.includes(n))).map((v) => v.season);
    const next = done.length ? Math.max(...done) + 1 : 1;
    const season = !series ? null : m.seasons
      ? h('select', { 'aria-label': t('season_label') }, Array.from({ length: m.seasons }, (_, i) =>
        h('option', { value: i + 1, selected: i + 1 === Math.min(next, m.seasons) }, t('season', i + 1))))
      : h('input', { type: 'number', min: 1, max: 99, value: next, class: 'num', 'aria-label': t('season_label') });

    let when = 'today';
    const dayInput = h('input', { type: 'date', max: today(), value: today(), hidden: true, 'aria-label': t('date') });
    const WHEN = [['today', t('today')], ['yesterday', t('yesterday')], ['date', t('pick_date')], ['none', t('dont_know')]];
    const whenBox = h('div', { class: 'seg-buttons', role: 'group', 'aria-label': t('when') }, WHEN.map(([k, label]) =>
      h('button', { type: 'button', 'data-k': k, 'aria-pressed': String(k === when), onclick: () => {
        when = k;
        for (const b of whenBox.children) b.setAttribute('aria-pressed', String(b.dataset.k === k));
        dayInput.hidden = k !== 'date';
        if (k === 'date') dayInput.focus();
      } }, label)));
    const err = h('p', { class: 'error', role: 'alert' });
    const save = async () => {
      err.textContent = '';
      const present = who.chosen();
      if (!present.length) { err.textContent = t('need_who'); return; }
      const day = { today: today(), yesterday: yesterday(), date: dayInput.value, none: null }[when];
      if (when === 'date' && !day) { err.textContent = t('need_date'); return; }
      try {
        reload(await api('POST', `/api/movies/${m.id}/viewings`, { present, watched_on: day, season: series ? Number(season.value) : null }));
      } catch (e) { err.textContent = e.message; }
    };

    const history = m.viewings.length
      ? h('ul', { class: 'viewings' }, viewingRows(m.viewings).map((v) => {
        const lo = Math.min(...v.seasons), hi = Math.max(...v.seasons);
        const what = !v.seasons.length ? null : v.seasons.length > 1 ? t('seasons', `${lo}–${hi}`) : t('season', lo);
        const drop = () => {
          if (!confirm(v.ids.length > 1 ? t('delete_entries', v.ids.length) : t('delete_entry'))) return;
          reload(Promise.all(v.ids.map((id) => api('DELETE', `/api/viewings/${id}`))).then(() => null));
        };
        return h('li', {},
          avatars(v.present, groupName(v.present)),
          h('span', { class: 'viewing-text' }, [what, fmtDay(v.watched_on), groupName(v.present)].filter(Boolean).join(' · '),
            v.note ? h('span', { class: 'muted' }, ` · ${v.note}`) : null),
          h('button', { type: 'button', class: 'icon', title: t('delete_entry_title'),
            'aria-label': t('delete_entry_label', what, v.watched_on ? fmtDay(v.watched_on) : null), onclick: drop }, '×'));
      }))
      : null;

    return h('section', {}, h('h3', {}, t('watched_heading', series)), history,
      h('div', { class: 'log' },
        h('div', { class: 'log-row' }, h('span', { class: 'label' }, t('who_was_there')), who),
        h('div', { class: 'log-row' }, h('span', { class: 'label' }, t('when')), whenBox, dayInput),
        h('div', { class: 'log-row log-actions' }, season,
          h('button', { type: 'button', class: 'primary', onclick: save }, series ? t('season_done') : t('mark_watched'))),
        err));
  }

  // Catching up logs a series as one entry per season: rows of the same
  // day and people with adjacent seasons show as one.
  function viewingRows(list) {
    const rows = [];
    for (const v of list) {
      const last = rows[rows.length - 1];
      if (last && v.season && last.seasons.length && !v.note && !last.note && v.watched_on === last.watched_on
          && v.present.join() === last.present.join() && Math.abs(v.season - last.seasons[last.seasons.length - 1]) === 1) {
        last.seasons.push(v.season);
        last.ids.push(v.id);
      } else rows.push({ ...v, seasons: v.season ? [v.season] : [], ids: [v.id] });
    }
    return rows;
  }

  function ratingRows(m) {
    const byPerson = new Map(m.ratings.map((r) => [r.person, r.stars]));
    const who = [...names(), ...m.ratings.map((r) => r.person).filter((n) => !names().includes(n))];
    return h('div', { class: 'rate-rows' }, who.map((n) => rater(m, n, byPerson.get(n) || 0)));
  }

  // Five stars, each with a left and a right half: ten points. onPick
  // gets the points of a tap; show(v) paints a value.
  function starInput(label, name, onPick) {
    let current = 0;
    const group = h('span', { class: 'rate', role: 'radiogroup', 'aria-label': label });
    const starEls = [];
    const paint = (v) => starEls.forEach((st, i) => { st.className = `star ${v >= 2 * i + 2 ? 'full' : v === 2 * i + 1 ? 'half' : ''}`; });
    for (let i = 0; i < 5; i++) {
      const star = h('span', { class: 'star' }, h('span', { class: 'glyph', 'aria-hidden': 'true' }, '★'));
      for (const v of [2 * i + 1, 2 * i + 2]) {
        star.append(h('label', { class: v % 2 ? 'half-l' : 'half-r', onpointerenter: () => paint(v) },
          h('input', { type: 'radio', class: 'sr-only', name, value: v, onchange: () => onPick(v) }),
          h('span', { class: 'sr-only' }, t('stars_n', num(v / 2)))));
      }
      starEls.push(star);
      group.append(star);
    }
    group.addEventListener('pointerleave', () => paint(current));
    group.show = (v) => {
      current = v;
      paint(v);
      for (const r of group.querySelectorAll('input')) r.checked = Number(r.value) === v;
    };
    return group;
  }

  // A rating row of the film page. A tap saves.
  function rater(m, n, initial) {
    let current = initial;
    const value = h('span', { class: 'rate-value small muted' });
    const clear = h('button', { type: 'button', class: 'icon', title: t('remove_rating'), 'aria-label': t('remove_rating_of', n) }, '×');
    const show = (v) => {
      current = v;
      group.show(v);
      value.textContent = v ? num(v / 2) : t('not_yet');
      clear.hidden = !v;
    };
    const save = async (v) => {
      const before = current;
      show(v);
      try {
        const fresh = await api('POST', `/api/movies/${m.id}/ratings`, { person: n, stars: v || null });
        m.ratings = fresh.ratings;
        render();
      } catch (e) { show(before); alert(e.message); }
    };
    const group = starInput(t('rating_of', n), `rate-${m.id}-${n}`, save);
    clear.addEventListener('click', () => save(0));
    show(current);
    return h('div', { class: 'rate-row' }, h('span', { class: 'who' }, avatar(n), h('span', {}, n)), group, value, clear);
  }

  function wantSection(m, reload) {
    const series = m.kind === 'serie';
    const seen = seenBy(m);
    // A series someone started but is not through yet: they go on, not again.
    const lastSeason = (n) => Math.max(0, ...m.viewings.filter((v) => v.season && v.present.includes(n)).map((v) => v.season));
    const started = series ? seen.filter((n) => lastSeason(n) && lastSeason(n) < (m.seasons || 0)) : [];
    const done = seen.filter((n) => !started.includes(n));
    const hint = h('p', { class: 'small muted' });
    const explain = () => {
      const again = m.wanted_by.filter((n) => done.includes(n));
      const going = m.wanted_by.filter((n) => started.includes(n));
      const fresh = m.wanted_by.filter((n) => !seen.includes(n));
      const parts = [
        again.length ? t('want_again', joinNames(again), again.length, series) : null,
        going.length ? t('want_going_on', joinNames(going), going.length) : null,
        fresh.length && (again.length || going.length) ? t('want_new_for', joinNames(fresh), series) : null,
      ].filter(Boolean);
      hint.replaceChildren(parts.length ? h('span', { class: 'again-text' }, `${parts.join(', ')}.`)
        : seen.length ? t('want_hint_seen') : t('want_hint'));
    };
    const marks = Object.fromEntries([...done.map((n) => [n, '↻']), ...started.map((n) => [n, '▸'])]);
    const title = t('who_wants', series, seen.length > 0);
    const pk = picker({ label: title, selected: m.wanted_by, marks, onToggle: async (n, on) => {
      try {
        const fresh = await api('POST', `/api/movies/${m.id}/wants`, { person: n, on });
        // Wanting it ends "no interest": the page below changes too.
        if (on && m.no_interest.includes(n)) { reload(fresh); return; }
        m.wanted_by = fresh.wanted_by;
        explain();
        render();
      } catch (e) { alert(e.message); openMovie(m.id); }
    } });
    explain();
    return h('section', {}, h('h3', {}, title), pk, hint, m.tmdb_id ? noInterestBox(m, reload) : null);
  }

  // Stored under the TMDB id, like the answers when catching up.
  const nopeOpen = new Set();
  function noInterestBox(m, reload) {
    const pk = picker({ label: t('no_interest'), selected: m.no_interest, onToggle: (n, on) =>
      reload(api('POST', `/api/movies/${m.id}/no-interest`, { person: n, on })) });
    pk.classList.add('nope');
    return h('details', { class: 'more nope-box', open: m.no_interest.length > 0 || nopeOpen.has(m.id),
      ontoggle: (e) => { if (e.target.open) nopeOpen.add(m.id); else nopeOpen.delete(m.id); } },
    h('summary', {}, m.no_interest.length ? t('no_interest_summary', joinNames(m.no_interest)) : t('no_interest_question')),
    h('p', { class: 'small muted' }, t('no_interest_hint')),
    pk);
  }

  async function removeMovie(m) {
    // Say what goes with the film: the cascade also drops its evenings and ratings.
    const lost = [
      m.viewings.length ? t('lost_entries', m.viewings.length) : null,
      m.ratings.length ? t('lost_ratings', m.ratings.length) : null,
    ].filter(Boolean);
    if (!confirm(t('confirm_delete', m.title, lost.length ? t('lost_detail', joinNames(lost)) : ''))) return;
    try {
      await api('DELETE', `/api/movies/${m.id}`);
      $('movie-dialog').close();
      render();
    } catch (err) { alert(err.message); }
  }

  // ---------- settings ----------

  function setupSettings() {
    const dlg = $('settings-dialog');
    const close = () => dlg.close();
    $('settings-done').addEventListener('click', close);
    $('settings-close').addEventListener('click', close);
    dlg.addEventListener('close', () => { buildFilters(); render(); });
    $('settings-open').addEventListener('click', () => {
      renderLoginSettings();
      renderPeopleSettings();
      renderStreamingSettings();
      renderLanguageSettings();
      dlg.showModal();
    });
  }

  // Who is signed in here, and the household's devices; only with a login.
  async function renderLoginSettings() {
    const box = $('settings-login');
    const me = state.info.login;
    box.hidden = !me;
    if (!me) return;
    const err = h('p', { class: 'error', role: 'alert' });
    const attempt = async (call) => {
      try { await call(); } catch (e) { err.textContent = e.message; }
    };
    const head = h('h3', {}, t('login'));
    const list = h('ul', { class: 'people-list' });
    const out = h('button', { type: 'button', onclick: () => attempt(async () => {
      await api('DELETE', `/api/sessions/${me.session}`);
      await api('GET', '/api/state');
    }) }, t('sign_out'));
    const select = me.account == null ? null : h('select', { id: 'whoami-select', onchange: (e) => attempt(async () => {
      state.info = await api('PUT', '/api/account', { person: e.target.value || null });
    }) },
    h('option', { value: '', selected: !me.person }, t('whoami_nobody')),
    people().map((p) => h('option', { value: p.name, selected: p.name === me.person }, p.name)));
    box.replaceChildren(head,
      h('div', { class: 'login-row' }, h('span', {}, me.account == null ? t('signed_in_by_link') : t('signed_in_as', me.account)), out),
      select ? h('div', { class: 'login-row' }, h('label', { for: 'whoami-select' }, t('whoami_label')), select) : '',
      h('p', { class: 'small muted' }, t('devices_hint')), list, err);
    await attempt(async () => {
      const { items, current } = await api('GET', '/api/sessions');
      list.replaceChildren(...items.map((s) => h('li', { class: 'device-row' },
        h('span', {}, h('strong', {}, s.kind === 'app' ? t('device_app', s.device) : s.device), ` ${s.account ?? t('device_link')}`,
          h('span', { class: 'small muted' }, s.id === current ? t('device_here') : t('device_used', fmtDay(s.used_at.slice(0, 10))))),
        s.id === current ? null : h('button', { type: 'button', class: 'danger', 'aria-label': t('device_remove', s.device, s.account ?? t('device_link')),
          onclick: () => attempt(async () => {
            await api('DELETE', `/api/sessions/${s.id}`);
            await renderLoginSettings();
          }) }, t('sign_out')))));
    });
  }

  function deleteText(p) {
    const u = p.usage;
    const lost = [u.wants ? t('person_wishes', u.wants) : null, u.ratings ? t('person_ratings', u.ratings) : null].filter(Boolean);
    return [t('person_delete', p.name),
      lost.length ? t('person_loses', joinNames(lost)) : null,
      u.viewings ? t('person_evenings', p.name, u.viewings) : null,
      t('person_hide_hint')].filter(Boolean).join(' ');
  }

  // The people with rename, hide and delete, and a field to add one; for
  // the settings and the first start. again() draws it anew.
  function peopleEditor(again) {
    const err = h('p', { class: 'error', role: 'alert' });
    const apply = async (promise, added) => {
      try {
        state.info = await promise;
        buildFilters();
        again();
        if (added) document.querySelector('dialog[open] .person-add input, #view .person-add input')?.focus();
      } catch (e) { err.textContent = e.message; }
    };
    const ladder = state.info.ratings || [];
    const rows = people().map((p) => h('li', { class: `person-row ${p.hidden ? 'is-hidden' : ''}` },
      avatar(p.name),
      h('input', { value: p.name, maxlength: 30, autocomplete: 'off', 'aria-label': t('name_of', p.name),
        onchange: (e) => apply(api('PUT', `/api/people/${p.id}`, { name: e.target.value })) }),
      ladder.length > 1 ? h('select', { 'aria-label': t('age_limit_of', p.name), title: t('age_limit_of', p.name),
        onchange: (e) => apply(api('PUT', `/api/people/${p.id}`, { max_rating: e.target.value || null })) },
      h('option', { value: '', selected: !p.max_rating }, t('age_all')),
      ladder.slice(0, -1).map((r) => h('option', { value: r, selected: p.max_rating === r }, t('age_up_to', ageLabel(r))))) : null,
      p.hidden ? h('span', { class: 'badge' }, t('hidden')) : null,
      h('button', { type: 'button', onclick: () => apply(api('PUT', `/api/people/${p.id}`, { hidden: !p.hidden })) }, p.hidden ? t('show') : t('hide')),
      h('button', { type: 'button', class: 'danger', onclick: () => { if (confirm(deleteText(p))) apply(api('DELETE', `/api/people/${p.id}`)); } }, t('delete'))));
    const add = h('form', { class: 'person-add', onsubmit: (e) => {
      e.preventDefault();
      apply(api('POST', '/api/people', { name: e.target.elements.name.value }), true);
    } },
    h('input', { name: 'name', placeholder: t('new_person'), 'aria-label': t('new_person_label'), autocomplete: 'off', maxlength: 30, required: true }),
    h('button', { type: 'submit' }, t('add')));
    return [rows.length ? h('ul', { class: 'people-list' }, rows) : null, add, err];
  }

  function renderPeopleSettings() {
    $('settings-people').replaceChildren(h('h3', {}, t('people')),
      h('p', { class: 'small muted' }, t('people_hint')), ...peopleEditor(renderPeopleSettings).filter(Boolean));
  }

  async function renderStreamingSettings() {
    const box = $('settings-streaming');
    const head = h('h3', {}, t('streaming'));
    if (!state.info.tmdb) { box.replaceChildren(head, message(t('streaming_needs_tmdb'), 'hint')); return; }
    box.replaceChildren(head, message(t('loading_services')));
    let items;
    try { ({ items } = await api('GET', '/api/provider-catalog')); } catch (e) { box.replaceChildren(head, message(e.message, 'error')); return; }
    const s = state.info;
    const err = h('p', { class: 'error', role: 'alert' });
    const save = async (patch) => {
      err.textContent = '';
      try { state.info = await api('PUT', '/api/settings', patch); } catch (e) { err.textContent = e.message; }
    };
    const has = (list, it) => it.ids.some((id) => list.includes(id));
    const mine = new Set(items.filter((it) => has(s.my_providers, it)).map((it) => it.id));
    const stores = new Set(items.filter((it) => has(s.my_stores, it)).map((it) => it.id));
    // A shop with free offers too (Rakuten TV) shows under both, with the count of each.
    const pick = (it, set, key, cat) => h('label', { class: 'check provider-pick', 'data-name': it.name.toLowerCase() },
      h('input', { type: 'checkbox', checked: set.has(it.id), onchange: (e) => {
        if (e.target.checked) set.add(it.id); else set.delete(it.id);
        save({ [key]: [...set] });
      } }),
      it.logo ? h('img', { src: LOGO + it.logo, alt: '', loading: 'lazy' }) : h('span', { class: 'logo-gap' }),
      h('span', { class: 'pick-name' }, it.name),
      ((n) => n ? h('span', { class: 'pick-count', title: t('titles_at', n) }, n) : null)(cat ? it.counts[cat] : it.titles));
    const list = (cat, set, key) => h('div', { class: 'provider-list' },
      items.filter((it) => it.category === cat || it.also.includes(cat)).map((it) => pick(it, set, key, cat)));
    const switchBox = (checked, text, onchange) => h('label', { class: 'check switch' },
      h('input', { type: 'checkbox', checked, onchange: (e) => onchange(e.target.checked) }), h('span', {}, text));
    const lock = (el, off) => { el.classList.toggle('is-off', off); for (const i of el.querySelectorAll('input')) i.disabled = off; };

    const freeList = list('free', mine, 'my_providers');
    const shopList = list('store', stores, 'my_stores');
    lock(freeList, s.free_all);
    lock(shopList, !s.buy);
    // A folded list with its own search; open when something in it is ticked.
    const more = (cat, title, hint, label = (it) => it) => {
      const its = items.filter((it) => it.category === cat);
      if (!its.length) return null;
      const lst = h('div', { class: 'provider-list' }, its.map((it) => pick(label(it), mine, 'my_providers')));
      const find = h('input', { type: 'search', placeholder: t('find_service'), 'aria-label': t('search_in', title), autocomplete: 'off',
        oninput: (e) => {
          const q = e.target.value.trim().toLowerCase();
          for (const l of lst.children) l.hidden = q && !l.dataset.name.includes(q);
        } });
      return h('details', { class: 'more', open: its.some((it) => mine.has(it.id)) },
        h('summary', {}, `${title} (${its.length})`), h('p', { class: 'small muted' }, hint), find, lst);
    };
    const channelName = (it) => ({ ...it, name: it.name.replace(/\s+am(a)?zon channel\s*$/i, '').trim() || it.name });

    box.replaceChildren(head,
      h('p', { class: 'small muted' }, t('streaming_hint')),
      h('h4', {}, t('subscription')), list('abo', mine, 'my_providers'),
      more('channel', t('channels'), t('channels_hint'), channelName),
      h('h4', {}, t('free_heading')),
      switchBox(s.free_all, t('free_all'), (on) => { lock(freeList, on); save({ free_all: on }); }),
      freeList,
      h('h4', {}, t('rent_buy')),
      switchBox(s.buy, t('show_shops'), (on) => { lock(shopList, !on); save({ buy: on }); }),
      h('p', { class: 'small muted' }, t('shops_hint')),
      shopList,
      more('other', t('more_services'), t('more_services_hint')),
      err);
  }

  // Automatic follows the browser; a choice holds on this device only.
  function renderLanguageSettings() {
    const saved = store.get(LANG_KEY);
    const select = h('select', { id: 'lang-select', onchange: (e) => {
      store.set(LANG_KEY, e.target.value || null);
      useLanguage();
      renderFoot();
      buildFilters();
      renderLoginSettings();
      renderPeopleSettings();
      renderStreamingSettings();
      renderLanguageSettings();
      render();
    } },
    h('option', { value: '', selected: !LANGS.some((l) => l.code === saved) }, t('language_auto', browserLanguage().name)),
    LANGS.map((l) => h('option', { value: l.code, lang: l.code, selected: l.code === saved }, l.name)));
    $('settings-language').replaceChildren(h('label', { for: 'lang-select' }, t('language')), select);
  }

  // ---------- add a film ----------

  function existingCard(e, open) {
    return h('div', { class: 'existing' }, poster(e, 'small'),
      h('div', {},
        h('p', { class: 'existing-title' }, h('span', { class: 'tag listed' }, t('already_there')), ' ', h('strong', {}, titleText(e))),
        h('p', { class: 'small' }, e.wanted_by.length ? [avatars(e.wanted_by), ' ', t('on_list_of', joinNames(e.wanted_by))] : t('on_no_list')),
        e.seen_by.length ? h('p', { class: 'small' }, t('seen_by', joinNames(e.seen_by), e.last_watched ? fmtDay(e.last_watched) : null)) : null,
        h('button', { type: 'button', class: 'linkish', onclick: open }, t('open'))));
  }

  function setupAdd() {
    const dlg = $('add-dialog');
    const form = $('add-form');
    const err = $('add-error');
    const results = $('add-results');
    const existingBox = $('add-existing');
    let picked = null;
    let existing = null;
    let wants = null;
    let timer;
    let seq = 0;

    const setWants = () => {
      const again = Boolean(existing && existing.seen_by.length);
      const marks = existing ? Object.fromEntries(existing.seen_by.map((n) => [n, '↻'])) : {};
      wants = picker({ label: t('who_wants_this', false), selected: state.who, locked: existing ? existing.wanted_by : [], marks });
      $('add-wants').replaceChildren(h('span', { class: 'label' }, t('who_wants_this', again)), wants);
      $('add-submit').textContent = existing ? t('to_watchlist') : t('add');
    };
    const showExisting = (e) => {
      existing = e;
      existingBox.hidden = !e;
      existingBox.replaceChildren(...(e ? [existingCard(e, () => { dlg.close(); openMovie(e.id); })] : []));
      setWants();
    };

    const row = (item, ex, onpick, checked) => h('label', { class: `hit ${ex ? 'is-there' : ''}` },
      h('input', { type: 'radio', name: 'hit', checked, onchange: onpick }), poster(item, 'tiny'),
      h('span', { class: 'hit-title' }, titleText(item)),
      h('span', { class: 'badge' }, t(item.kind)),
      ex && !ex.lib ? h('span', { class: 'tag listed' }, t('on_shelf_tag')) : null,
      ex && ex.wanted_by.length ? avatars(ex.wanted_by, t('on_list_label', joinNames(ex.wanted_by))) : null);

    async function lookup() {
      const q = form.elements.title.value.trim();
      const mine = ++seq;
      if (q.length < 2) { results.replaceChildren(); return; }
      const [lib, hits] = await Promise.all([
        api('GET', `/api/library-match?q=${encodeURIComponent(q)}`).catch(() => ({ items: [] })),
        state.info.tmdb ? api('GET', `/api/tmdb/search?q=${encodeURIComponent(q)}`).catch((e) => ({ items: [], error: e.message })) : { items: [] }]);
      if (mine !== seq) return;
      const shown = new Set(lib.items.map((e) => e.id));
      const parts = [];
      if (lib.items.length) {
        const exact = lib.items.find((e) => normTitle(e.title) === normTitle(q));
        parts.push(h('fieldset', { class: 'hits there' }, h('legend', {}, t('already_there')),
          lib.items.map((e) => row(e, { ...e, lib: true }, () => { picked = null; showExisting(e); }, e === exact))));
        if (exact) showExisting(exact);
      }
      const fresh = hits.items.filter((it) => !(it.existing && shown.has(it.existing.id)));
      if (fresh.length) {
        parts.push(h('fieldset', { class: 'hits' }, h('legend', {}, t('tmdb_hits')),
          fresh.map((it) => row(it, it.existing, () => {
            picked = it;
            form.elements.kind.value = it.kind;
            showExisting(it.existing);
          }, false))));
      }
      if (hits.error) parts.push(message(hits.error, 'error'));
      results.replaceChildren(...parts);
    }

    $('add-open').addEventListener('click', () => {
      form.reset(); err.textContent = ''; results.replaceChildren(); picked = null; showExisting(null); dlg.showModal();
    });
    $('add-cancel').addEventListener('click', () => dlg.close());
    form.elements.title.addEventListener('input', () => {
      clearTimeout(timer);
      picked = null;
      showExisting(null);
      timer = setTimeout(lookup, 300);
    });
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      err.textContent = '';
      const chosen = wants.chosen();
      try {
        let id;
        if (existing) {
          for (const n of chosen.filter((x) => !existing.wanted_by.includes(x))) {
            await api('POST', `/api/movies/${existing.id}/wants`, { person: n, on: true });
          }
          id = existing.id;
        } else {
          const f = new FormData(form);
          const m = await api('POST', '/api/movies', { title: f.get('title'), year: f.get('year') || null,
            tmdb_id: picked ? picked.tmdb_id : null, kind: picked ? picked.kind : f.get('kind'), wanted_by: chosen });
          id = m.id;
        }
        dlg.close();
        render();
        openMovie(id);
      } catch (ex) { err.textContent = ex.message; }
    });
  }

  // ---------- start ----------

  // Unknown fragments (the skip link) keep the tab.
  function readHash() {
    const raw = location.hash.slice(1);
    // #title/12 opens a title, as a notification links it.
    const link = raw.match(/^title\/(\d+)$/);
    if (link) {
      history.replaceState(null, '', `#${state.tab}`);
      openMovie(Number(link[1])).catch((e) => alert(e.message));
      return;
    }
    const tab = OLD_TABS[raw] || raw;
    if (TABS.includes(tab)) state.tab = tab;
    else if (!raw) state.tab = 'watched';
    if (OLD_TABS[raw]) history.replaceState(null, '', `#${tab}`);
  }

  // TMDB's terms (section 3, 20 October 2023) ask for their logo and this
  // notice, word for word, so it stays English in every language.
  const TMDB_NOTICE = 'This application uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB.';

  function renderFoot() {
    $('foot').replaceChildren(
      h('p', {}, h('button', { type: 'button', class: 'linkish', onclick: () => openReview(reviewYear()) }, t('review'))),
      ...(state.info.tmdb ? [
        // TMDB's logo as they publish it, unchanged and smaller than our own;
        // the sentence after it says the same for screen readers.
        h('img', { class: 'tmdb-logo', src: 'tmdb.svg', alt: '' }),
        h('p', {}, t('foot_tmdb')),
        h('p', { lang: 'en' }, TMDB_NOTICE),
      ] : [h('p', {}, t('foot_no_tmdb'))]));
  }

  // ---------- Netflix history ----------

  const nf = {};

  function openNetflix() {
    Object.assign(nf, { person: state.who[0], items: null, busy: '', error: '', done: null });
    showNetflix();
    $('import-dialog').showModal();
  }

  async function netflixCall(busy, run) {
    Object.assign(nf, { busy, error: '' });
    showNetflix();
    try { await run(); } catch (e) { nf.error = e.message; }
    nf.busy = '';
    showNetflix();
  }

  const readNetflix = (file) => file && netflixCall(t('netflix_matching'), async () => {
    nf.items = (await api('POST', '/api/import/netflix', { person: nf.person, csv: await file.text() })).items;
  });

  const applyNetflix = (items) => netflixCall(t('netflix_saving'), async () => {
    nf.done = await api('POST', '/api/import/netflix/apply', { person: nf.person, items });
    catchup.key = null;
    render();
  });

  function netflixRow(it) {
    const box = h('input', { type: 'checkbox', checked: ['new', 'partly'].includes(it.status), disabled: !it.match });
    const meta = [it.match ? t(it.match.kind) : null, it.match && it.match.title !== it.name ? `Netflix: ${it.name}` : null,
      it.seasons.length ? seasonsSeen(it.seasons.map((s) => s.season)) : null, it.last ? t('last_watched', fmtDay(it.last)) : null];
    const row = h('li', {}, h('label', { class: 'import-row' }, box, poster(it.match || { title: it.name }, 'tiny'),
      h('span', { class: 'review-name' }, h('strong', {}, it.match ? titleText(it.match) : it.name),
        h('span', { class: 'muted small import-meta' }, meta.filter(Boolean).join(' · '))),
      it.status === 'new' ? null : h('span', { class: 'small muted' }, t(`netflix_${it.status}`))));
    row.chosen = () => (box.checked ? { ...it.match, last: it.last, seasons: it.seasons } : null);
    return row;
  }

  function showNetflix() {
    const close = () => $('import-dialog').close();
    let content;
    if (nf.done) {
      content = [message(t('netflix_done', nf.done.titles, nf.done.viewings, nf.person)),
        h('div', { class: 'actions' }, h('button', { type: 'button', class: 'primary', onclick: close }, t('done')))];
    } else if (nf.busy) {
      content = [message(nf.busy)];
    } else if (!nf.items) {
      const file = h('input', { type: 'file', accept: '.csv,text/csv', onchange: () => readNetflix(file.files[0]) });
      content = [h('p', {}, t('netflix_how')), h('label', { class: 'field' }, h('span', {}, t('netflix_file')), file)];
    } else {
      const rows = nf.items.map(netflixRow);
      const fresh = nf.items.filter((it) => it.status !== 'seen' && it.match).length;
      content = [h('p', {}, t('netflix_found', nf.items.length, fresh, nf.person)), h('ul', { class: 'review-list' }, rows),
        h('div', { class: 'actions' }, h('button', { type: 'button', onclick: close }, t('cancel')),
          h('button', { type: 'button', class: 'primary', onclick: () => {
            const items = rows.map((r) => r.chosen()).filter(Boolean);
            if (items.length) applyNetflix(items);
          } }, t('netflix_apply')))];
    }
    $('import-body').replaceChildren(
      h('div', { class: 'dialog-head' }, h('h2', { id: 'import-title' }, t('netflix_title', nf.person)),
        h('button', { type: 'button', class: 'close', 'aria-label': t('close'), title: t('close'), onclick: close }, '×')),
      ...content, nf.error ? message(nf.error, 'error') : '');
  }

  // ---------- review ----------

  // In December the year so far, in January the one before, once it has
  // enough dated evenings; otherwise all time (null).
  function reviewYear() {
    const d = new Date();
    const y = d.getMonth() === 11 ? d.getFullYear() : d.getMonth() === 0 ? d.getFullYear() - 1 : null;
    const hit = state.info.years.find((x) => x.year === y);
    return hit && hit.evenings >= REVIEW_MIN ? y : null;
  }

  async function openReview(year) {
    const dlg = $('review-dialog');
    renderReview(await api('GET', `/api/review?${new URLSearchParams(year ? { year } : {})}`));
    if (!dlg.open) dlg.showModal();
  }

  function renderReview(r) {
    const link = (m) => h('button', { type: 'button', class: 'linkish', onclick: () => openMovie(m.id) }, titleText(m));
    const stat = (n, label) => h('div', { class: 'stat' }, h('strong', {}, num(n)), h('span', {}, label));
    const part = (heading, ...content) => h('section', {}, h('h3', {}, heading), ...content);
    const month = (n) => new Intl.DateTimeFormat(fmt.locale, { month: 'long', timeZone: 'UTC' }).format(new Date(Date.UTC(2000, n - 1, 1)));
    const scope = h('fieldset', { class: 'seg' }, h('legend', { class: 'sr-only' }, t('review_scope')),
      [null, ...r.years.map((y) => y.year)].map((y) => h('label', {},
        h('input', { type: 'radio', name: 'review-year', checked: y === r.year, onchange: () => openReview(y) }),
        h('span', {}, y || t('review_all')))));
    const content = !r.evenings ? [message(t('review_empty'))] : [
      h('div', { class: 'stats' },
        stat(r.evenings, t('review_evenings', r.evenings)), stat(r.films, t('review_films', r.films)),
        stat(r.series, t('review_series', r.series)), r.seasons ? stat(r.seasons, t('review_seasons', r.seasons)) : null,
        r.hours ? stat(r.hours, t('review_hours', r.hours)) : null),
      !r.year && r.undated ? h('p', { class: 'muted small' }, t('review_undated', r.undated)) : null,
      r.top.length ? part(t('review_top'), h('ol', { class: 'review-list' }, r.top.map((m) => h('li', {},
        poster(m, 'tiny'), h('span', { class: 'review-name' }, link(m), h('span', { class: 'muted small' }, ` · ${t('review_ratings', m.ratings)}`)),
        stars(Math.round(m.average)))))) : null,
      part(t('review_people'), h('ul', { class: 'review-list' }, r.people.map((p) => h('li', {},
        avatar(p.name), h('span', { class: 'review-name' }, h('strong', {}, p.name), ` · ${t('review_person', p.evenings, p.titles)}`,
          p.favorite ? h('span', { class: 'muted small review-fav' }, t('review_favorite'), ' ', link(p.favorite)) : null),
        p.average ? stars(Math.round(p.average)) : null)))),
      r.together.length ? part(t('review_together'), h('p', { class: 'chips' }, r.together.map((g) =>
        h('span', { class: 'chip group' }, avatars(g.names), `${groupName(g.names)} · ${t('review_evenings_n', g.evenings)}`)))) : null,
      r.split.length ? part(t('review_split'), h('ul', { class: 'review-list' }, r.split.map((m) => h('li', {},
        poster(m, 'tiny'), h('span', { class: 'review-name' }, link(m)),
        h('span', { class: 'review-pair' }, avatar(m.high.person), stars(m.high.stars), avatar(m.low.person), stars(m.low.stars)))))) : null,
      r.genres.length ? part(t('review_genres'), h('p', { class: 'chips' }, r.genres.map((g) => h('span', { class: 'chip' }, `${g.genre} · ${g.titles}`))),
        r.decade ? h('p', { class: 'small' }, t('review_decade', r.decade.decade, r.decade.titles)) : null,
        r.month ? h('p', { class: 'small' }, t('review_month', month(r.month.month), r.month.evenings)) : null) : null,
      r.again.length ? part(t('review_again'), h('ul', { class: 'review-list' }, r.again.map((m) => h('li', {},
        poster(m, 'tiny'), h('span', { class: 'review-name' }, link(m)), h('span', { class: 'small' }, t('times_seen', m.times)))))) : null,
    ];
    $('review-body').replaceChildren(
      h('div', { class: 'dialog-head' }, h('h2', { id: 'review-title' }, r.year ? t('review_year', r.year) : t('review')),
        h('button', { type: 'button', class: 'close', 'aria-label': t('close'), title: t('close'), onclick: () => $('review-dialog').close() }, '×')),
      r.years.length ? scope : '', ...content.filter(Boolean));
  }

  async function start() {
    state.info = await api('GET', '/api/state');
    // No people yet: a new installation asks for them first.
    state.welcome = !people().length;
    const me = state.info.login?.person;
    try { state.who = JSON.parse(store.get(WHO_KEY)) || (me ? [me] : []); } catch { state.who = []; }
    try {
      const back = sessionStorage.getItem(BACK_KEY);
      sessionStorage.removeItem(BACK_KEY);
      if (back && !location.hash) history.replaceState(null, '', back);
    } catch { /* starts at the first tab */ }
    if (KINDS.includes(store.get(KIND_KEY))) state.kind = store.get(KIND_KEY);
    readHash();
    buildFilters();
    setupAdd();
    setupSettings();
    $('filters').addEventListener('change', (e) => {
      if (e.target.name !== 'kind') return;
      state.kind = e.target.value;
      store.set(KIND_KEY, state.kind);
      render();
    });
    let timer;
    document.querySelector('#filters input[name=q]').addEventListener('input', (e) => {
      clearTimeout(timer);
      timer = setTimeout(() => { state.q = e.target.value.trim(); render(); }, 200);
    });
    $('filters').addEventListener('submit', (e) => e.preventDefault());
    window.addEventListener('hashchange', () => { readHash(); render(); });
    document.addEventListener('keydown', catchupKeys);
    renderFoot();
    render();
  }

  useLanguage();
  start().catch((e) => {
    if (e instanceof SignedOut) return;
    $('view').replaceChildren(message(t('load_failed', e.message), 'error'));
  });
})();
