/* The site's one script. Every page is complete HTML without it. It adds the
   choosing: a day, filters, distance from where you are, details in a dialog.

   build.py writes the markup it reads:
     .group            a heading with its .tiles; .day[data-date] is one day's events
     .tile             an event or a place, with data-mi and data-at (distance),
                       data-age, data-env, data-free, data-t (start-end), data-lib
     #days             the days to pick from: a week, or a calendar's weeks (.cal)
   Until it finishes, .wait keeps what it fills hidden, so nothing jumps. */
(function () {
  var DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  var MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
    'August', 'September', 'October', 'November', 'December'];

  function all(sel, el) { return [].slice.call((el || document).querySelectorAll(sel)); }
  function attr(el, name) { return el.getAttribute('data-' + name) || ''; }
  function make(tag, cls, text) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text) el.textContent = text;
    return el;
  }
  function plural(n, word) { return n + ' ' + word + (n === 1 ? '' : 's'); }
  function decode(s) { try { return decodeURIComponent(s); } catch (e) { return ''; } }
  function pad(n) { return ('0' + n).slice(-2); }
  function ymd(d) { return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()); }
  function dateOf(iso) { return new Date(iso + 'T00:00:00'); }
  function plus(iso, n) { var d = dateOf(iso); d.setDate(d.getDate() + n); return ymd(d); }
  function longDate(iso) {
    var d = dateOf(iso);
    return DAYS[d.getDay()] + ', ' + MONTHS[d.getMonth()] + ' ' + d.getDate();
  }

  var main = document.querySelector('main');
  var today = ymd(new Date());
  var strip = document.getElementById('days');
  var calendar = strip && strip.classList.contains('cal');
  var sheet = document.getElementById('sheet');
  var details = document.getElementById('details');
  if (!window.HTMLDialogElement) sheet = details = null;   /* tiles stay plain links */

  /* A tab left open overnight would go on calling yesterday today. */
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden && ymd(new Date()) !== today) location.reload();
  });

  /* Over: after 8pm, when organisers are closed, or once a published end time
     has passed. Without an end time we never guess. */
  function isOver(t, date) {
    var now = new Date(), end = attr(t, 't').split('-')[1];
    if (date !== today) return date < today;
    return now.getHours() >= 20 || !!end && end <= pad(now.getHours()) + ':' + pad(now.getMinutes());
  }

  /* What ended since the last build goes before anything is counted. */
  all('[data-ends]').forEach(function (t) {
    var ends = attr(t, 'ends'), plate = t.querySelector('.plate');
    if (ends && isOver(t, ends)) t.remove();
    else if (ends === today && plate) plate.textContent = plate.textContent.replace(/^(Sun|Mon|Tue|Wed|Thu|Fri|Sat)\b/, 'Today');
  });
  all('#seasonal, #list > .group').forEach(function (s) { if (!s.querySelector('.tile')) s.hidden = true; });
  /* A city page shows seven days, and is built with a couple to spare. */
  all('.day').forEach(function (day) {
    var date = attr(day, 'date');
    if (date < today || !calendar && date > plus(today, 6)) day.remove();
  });

  /* ---- Distance: from the town, or from you once you say where you are ---- */
  var loc = null;
  try { loc = JSON.parse(localStorage.getItem('owtk.loc')); } catch (e) {}

  function miles(t) {
    var at = attr(t, 'at').split(',');
    if (!loc || !at[1]) return t.hasAttribute('data-mi') ? +attr(t, 'mi') : null;
    var r = Math.PI / 180, a = Math.sin((at[0] - loc.lat) * r / 2), b = Math.sin((at[1] - loc.lon) * r / 2);
    return 7917.6 * Math.asin(Math.sqrt(a * a + Math.cos(loc.lat * r) * Math.cos(at[0] * r) * b * b));
  }
  function showMiles(d) { return (d < 10 ? Math.max(d, 0.1).toFixed(1) : Math.round(d)) + '\u00a0mi'; }
  function writeMiles(t) {
    var el = t.querySelector('.mi'), d = miles(t);
    if (!el) return;
    el.hidden = d === null;
    if (d !== null) el.textContent = showMiles(d);
  }

  /* ---- Filters: one set for events and places. Unset means any. ---- */
  var state = {};
  function option(key, value) {
    return sheet && all('input', sheet).filter(function (i) { return i.name === key && i.value === value && value; })[0];
  }
  /* Kept in the address (#list?age=0-2&env=indoor), so a refresh or a shared
     link keeps them. Older links used eage, eenv and edist for events. */
  location.hash.replace(/[?&]e?(age|env|dist|free)=([^&#]*)/g, function (_, key, value) {
    value = decode(value);
    if (option(key, value)) state[key] = value;
  });
  function matches(t) {
    var env = attr(t, 'env'), d;
    if (state.age && attr(t, 'age').split(' ').indexOf(state.age) < 0) return false;
    /* An unknown setting never hides an event: missing data is not a no. */
    if (state.env && env && env.split(' ').indexOf(state.env) < 0) return false;
    if (state.free && !attr(t, 'free')) return false;
    if (state.dist) {
      d = miles(t);
      if (d === null || d > +state.dist) return false;
    }
    return true;
  }

  function filtered() { return Object.keys(state).length > 0; }

  /* ---- Lists ---- */
  function by(key) {
    return function (a, b) { return a[key] < b[key] ? -1 : a[key] > b[key] ? 1 : 0; };
  }

  /* Sort, filter and shorten one group. Returns how many it has to offer. */
  function arrange(group) {
    var box = group.querySelector('.tiles'), date = attr(group, 'date'), seen = {}, ok, live, limit, more, rest, far;
    var open = group.hasAttribute('data-open') || calendar && date === picked;
    if (!box) return 0;
    var items = all('.tile', box).map(function (t, i) {
      var d = miles(t);
      t.order = t.order || i + 1;   /* as built, to go back to */
      writeMiles(t);
      return {
        el: t, order: t.order, d: d === null ? 99 : d, far: Math.round(d) > 10, title: t.querySelector('h3').textContent,
        time: attr(t, 't') || '99', over: date && isOver(t, date) ? 1 : 0
      };
    });
    ok = items.sort(by('order')).filter(function (x) { return matches(x.el); });
    live = ok.filter(function (x) { return !x.over; }).length;
    if (date) {
      /* Which to show first: what is nearest, one of each title before any
         repeats. Library sessions count as six miles farther, because every
         weekday has several and they would push out everything else. */
      ok.forEach(function (x) { x.score = x.d + (attr(x.el, 'lib') ? 6 : 0); });
      ok.sort(by('score'));
      ok.forEach(function (x) { x.turn = seen[x.title] = (seen[x.title] || 0) + 1; });
      ok.sort(function (a, b) { return a.over - b.over || a.turn - b.turn || a.score - b.score; });
    } else if (loc) ok.sort(by('d'));
    /* What has ended waits behind the button, unless that is all there is. */
    limit = Math.min(+window.getComputedStyle(box).getPropertyValue('--show') || 99, live || 99);
    rest = ok.splice(open ? ok.length : limit);
    /* Then in time order, with some held back to the end: repeats of a title on a
       city page; on a calendar's open day, which is long, what is far away. */
    if (date) {
      ok.forEach(function (x) { x.back = (calendar ? open && x.far : x.turn > 1) ? 1 : 0; });
      ok.sort(function (a, b) { return a.over - b.over || a.back - b.back || by('time')(a, b) || a.score - b.score; });
    }

    items.forEach(function (x) { x.el.hidden = true; });
    far = box.querySelector('.far');
    if (far) far.remove();
    ok.forEach(function (x, i) {
      x.el.hidden = false;
      x.el.classList.toggle('over', !!x.over);
      if (calendar && i && x.back && !x.over && !ok[i - 1].back) box.appendChild(make('p', 'far', 'Over 10 miles away'));
      box.appendChild(x.el);
    });
    more = group.querySelector('.expand');
    if (!more && rest.length) {
      more = make('button', 'pill expand');
      more.type = 'button';
      more.addEventListener('click', function () {
        var had = all('.tile:not([hidden])', box);
        group.setAttribute('data-open', '');
        arrange(group);
        all('.tile:not([hidden]) h3 a', box).some(function (a) {
          if (had.indexOf(a.closest('.tile')) < 0) { a.focus({ preventScroll: true }); return true; }
          return false;
        });
      });
      group.appendChild(more);
    }
    if (more) {
      more.hidden = !rest.length;
      more.textContent = rest.length + (rest.every(function (x) { return x.over; }) ? ' ended' : ' more');
    }
    return live;
  }

  /* ---- Days ---- */
  var cells = strip ? all('[data-date]', strip) : [];
  var picked = today, page = 0;

  function days() { return all('.day'); }
  function dayName(date) {
    var d = dateOf(date);
    return date === today ? 'Today' : date === plus(today, 1) ? 'Tomorrow'
      : DAYS[d.getDay()] + ', ' + MONTHS[d.getMonth()].slice(0, 3) + ' ' + d.getDate();
  }

  /* A city page shows the picked day, and the days after it only while there is
     little to show. A calendar shows two weeks from the picked date. */
  function showDays() {
    var tiles = 0, shown = 0;
    days().forEach(function (day) {
      var date = attr(day, 'date'), none = day.querySelector('.none'), n;
      var on = date >= picked && (calendar ? shown < 14 : tiles < 4);
      if (on) {
        n = arrange(day);
        on = n || date === picked;
        tiles += n;
        shown += 1;
      }
      day.hidden = !on;
      if (!on) return;
      day.querySelector('h2').textContent = dayName(date);
      if (!none) { none = make('p', 'none'); day.insertBefore(none, day.children[1]); }
      none.hidden = !!day.querySelector('.tile:not([hidden])');
      none.textContent = filtered() && day.querySelector('.tile') ? 'Nothing matches.' : 'Nothing listed.';
    });
    cells.forEach(function (c, i) {
      var on = attr(c, 'date') === picked;
      if (on) c.setAttribute('aria-current', 'true');
      else c.removeAttribute('aria-current');
      if (on) {
        strip.style.setProperty('--i', calendar ? i % 7 : cells.filter(function (o) { return !o.hidden; }).indexOf(c));
        strip.style.setProperty('--r', calendar ? Math.floor(i / 7) - firstWeek - page * 3 : 0);
      }
    });
    if (calendar) strip.classList.toggle('away', !cells.some(function (c) { return !c.hidden && c.hasAttribute('aria-current'); }));
  }

  function pick(date) {
    picked = date;
    if (calendar) {
      addLater();
      cells.forEach(function (c, i) {
        if (attr(c, 'date') === date) page = Math.floor((Math.floor(i / 7) - firstWeek) / 3);
      });
      turnPage(0);
    }
    showDays();
  }

  /* Dates past the first two weeks wait in a <template> until one is picked. */
  function addLater() {
    var later = document.querySelector('template');
    if (!later) return;
    document.getElementById('events').appendChild(later.content);
    later.remove();
    hint();
  }

  var firstWeek = 0;
  function turnPage(step) {
    var pages = Math.ceil((cells.length / 7 - firstWeek) / 3), on, a, b;
    page = Math.max(0, Math.min(pages - 1, page + step));
    on = cells.filter(function (c, i) {
      var row = Math.floor(i / 7) - firstWeek;
      c.hidden = row < page * 3 || row >= page * 3 + 3;
      return !c.hidden;
    });
    a = dateOf(attr(on[0], 'date'));
    b = dateOf(attr(on[on.length - 1], 'date'));
    document.querySelector('.pager b').textContent = MONTHS[a.getMonth()].slice(0, 3) + ' ' + a.getDate() + ' – ' +
      MONTHS[b.getMonth()].slice(0, 3) + ' ' + b.getDate();
    all('.pager button').forEach(function (x) { x.disabled = +attr(x, 'step') < 0 ? !page : page === pages - 1; });
  }

  function weekend() {
    var d = dateOf(today).getDay();
    return d === 0 || d === 6 ? today : plus(today, 6 - d);
  }

  if (strip) {
    cells.forEach(function (c, i) {
      var date = attr(c, 'date'), n = calendar ? +attr(c, 'n') : all('#d-' + date + ' .tile').length;
      if (date <= today) firstWeek = Math.floor(i / 7);
      if (date === today && !calendar) c.firstElementChild.textContent = 'Today';
      if (!calendar) c.hidden = date < today || date > plus(today, 6);
      if (date < today || c.hidden) c.removeAttribute('href');
      else if (c.nodeName === 'A') {
        c.href = '#d-' + date;
        c.setAttribute('aria-label', (date === today ? 'Today, ' : '') + longDate(date) + ', ' + (n ? plural(n, 'event') : 'nothing listed'));
      }
    });
    strip.addEventListener('click', function (e) {
      var c = e.target.closest('a[href]');
      if (!c) return;
      e.preventDefault();
      pick(attr(c, 'date'));
      saveHash(picked);
      document.getElementById('status').textContent = longDate(picked);
    });
    if (calendar) {
      if (!days().length) addLater();
      turnPage(0);
      all('.pager button').forEach(function (b) {
        b.addEventListener('click', function () { turnPage(+attr(b, 'step')); showDays(); });
      });
    }
    /* Open on today, or on the next day with something still to come. */
    days().some(function (day) {
      var date = attr(day, 'date');
      if (!all('.tile', day).some(function (t) { return !isOver(t, date); })) return false;
      picked = date;
      return true;
    });
  }

  /* ---- Everything that depends on the filters or the location ---- */
  function count(sel) {
    return all(sel).filter(function (t) {
      var day = t.closest('.day');
      return matches(t) && !(day && isOver(t, attr(day, 'date')));
    }).length;
  }
  function chip(text, clear) {
    var b = make('button', 'chip', text);
    b.type = 'button';
    b.setAttribute('aria-label', 'Remove filter: ' + text);
    b.addEventListener('click', function () {
      clear();
      update();
      document.querySelector('[data-sheet]').focus();
    });
    document.getElementById('active').appendChild(b);
  }
  function label(key) {
    var text = option(key, state[key]).nextElementSibling.textContent;
    return key === 'dist' ? 'Within ' + text : key === 'age' ? 'Ages ' + text : text;
  }

  function render() {
    var active = document.getElementById('active'), none = document.getElementById('none'), places = 0, n = 0, found = [];
    if (strip) showDays();
    all('.group:not(.day)').forEach(function (g) {
      if (!g.querySelector('.tile')) return;
      n = arrange(g);
      g.hidden = !n;
      places += n;
    });
    all('#seasonal .tile').forEach(writeMiles);
    all('[data-set]').forEach(function (b) {
      var set = attr(b, 'set').split('=');
      b.setAttribute('aria-pressed', set[1] ? state[set[0]] === set[1] : !state.env && !state.free);
    });
    if (!active) return;

    active.textContent = '';
    Object.keys(state).forEach(function (key) { chip(label(key), function () { delete state[key]; }); });
    if (loc) chip('Near ' + (loc.zip || 'you'), function () { setLoc(null); });
    active.parentNode.classList.toggle('has', !!active.firstChild);
    all('[data-sheet]').forEach(function (b) { b.classList.toggle('set', filtered()); });
    if (none) none.hidden = !!places;

    if (strip) found.push(plural(count('.day .tile'), 'event'));
    if (places || !strip) found.push(plural(places, 'place'));
    document.getElementById('go').textContent = 'Show ' + found.join(', ');
    document.getElementById('nearNote').textContent = loc ? 'Sorted by distance from ' + (loc.zip || 'you') + '.'
      : attr(main, 'name') ? 'Now: the middle of ' + attr(main, 'name') + '.' : '';
    all('[data-f="dist"]').forEach(function (f) { f.hidden = !loc && !attr(main, 'name'); });
    return found.join(', ');
  }
  function update() {
    document.getElementById('status').textContent = render();
    saveHash();
  }

  function query() {
    return Object.keys(state).map(function (k) { return k + '=' + encodeURIComponent(state[k]); }).join('&');
  }
  function saveHash(base) {
    var q = query();
    if (details && details.open) return;
    if (base === undefined) base = location.hash.slice(1).split('?')[0];
    history.replaceState(null, '', location.pathname + location.search +
      (base || q ? '#' + (base || 'list') + (q ? '?' + q : '') : ''));
  }

  /* ---- The filter sheet ---- */
  /* 942xx zips are state offices and PO boxes, all downtown. */
  var ZIPS = {
    '95608':[38.636,-121.328],'95609':[38.605,-121.337],'95610':[38.686,-121.273],
    '95611':[38.686,-121.273],'95615':[38.357,-121.568],'95621':[38.677,-121.309],
    '95624':[38.437,-121.302],'95626':[38.686,-121.472],'95628':[38.625,-121.260],
    '95630':[38.668,-121.159],'95632':[38.264,-121.299],'95638':[38.418,-121.075],
    '95639':[38.349,-121.505],'95641':[38.331,-121.513],'95652':[38.649,-121.386],
    '95655':[38.563,-121.192],'95660':[38.636,-121.380],'95662':[38.652,-121.228],
    '95670':[38.586,-121.263],'95671':[38.586,-121.263],'95673':[38.586,-121.357],
    '95678':[38.750,-121.289],'95683':[38.510,-121.121],'95693':[38.443,-121.213],
    '95741':[38.586,-121.263],'95742':[38.558,-121.183],'95757':[38.395,-121.430],
    '95758':[38.423,-121.412],'95759':[38.395,-121.430],'95763':[38.395,-121.430],
    '95811':[38.575,-121.497],'95812':[38.581,-121.494],'95813':[38.581,-121.494],
    '95814':[38.580,-121.491],'95815':[38.601,-121.449],'95816':[38.565,-121.470],
    '95817':[38.546,-121.462],'95818':[38.553,-121.497],'95819':[38.557,-121.446],
    '95820':[38.531,-121.453],'95821':[38.620,-121.399],'95822':[38.513,-121.491],
    '95823':[38.475,-121.446],'95824':[38.519,-121.443],'95825':[38.590,-121.399],
    '95826':[38.556,-121.381],'95827':[38.558,-121.343],'95828':[38.491,-121.406],
    '95829':[38.482,-121.364],'95830':[38.454,-121.377],'95831':[38.497,-121.521],
    '95832':[38.480,-121.502],'95833':[38.612,-121.499],'95834':[38.642,-121.497],
    '95835':[38.669,-121.518],'95836':[38.710,-121.530],'95837':[38.730,-121.598],
    '95838':[38.647,-121.442],'95841':[38.649,-121.355],'95842':[38.677,-121.348],
    '95843':[38.710,-121.349],'95860':[38.607,-121.381],'95864':[38.586,-121.379],
    '95866':[38.590,-121.399],'95899':[38.581,-121.494],
    '95601':[38.637,-120.980],'95603':[38.907,-121.080],'95648':[38.745,-121.183],
    '95650':[38.733,-121.184],'95661':[38.734,-121.237],'95663':[38.789,-121.190],
    '95677':[38.761,-121.259],'95681':[38.754,-121.177],'95703':[38.967,-120.905],
    '95722':[38.929,-121.051],'95746':[38.767,-121.169],'95747':[38.805,-121.202],
    '95602':[38.980,-121.103],'95614':[38.800,-120.887],'95633':[38.810,-120.890],
    '95634':[38.756,-120.795],'95636':[38.643,-120.593],'95651':[38.763,-120.920],
    '95664':[38.713,-120.998],'95667':[38.687,-120.836],'95672':[38.636,-121.069],
    '95682':[38.603,-120.943],'95709':[38.607,-120.750],'95726':[38.780,-120.486],
    '95762':[38.667,-121.069],'95619':[38.565,-120.808],'95623':[38.633,-120.836],
    '95684':[38.500,-120.866],'95613':[38.754,-121.042],'95658':[38.840,-121.232],
    '95668':[38.820,-121.377],'95674':[38.793,-121.512]
  };

  function setLoc(value) {
    loc = value;
    if (!loc && !attr(main, 'name')) delete state.dist;
    try {
      if (loc) localStorage.setItem('owtk.loc', JSON.stringify(loc));
      else localStorage.removeItem('owtk.loc');
    } catch (e) {}
  }

  if (sheet) {
    all('[data-sheet]').forEach(function (b) {
      b.addEventListener('click', function () {
        all('input[type=radio]', sheet).forEach(function (i) { i.checked = i.value === (state[i.name] || ''); });
        sheet.showModal();
      });
    });
    sheet.addEventListener('change', function (e) {
      if (e.target.type !== 'radio') return;
      if (e.target.value) state[e.target.name] = e.target.value;
      else delete state[e.target.name];
      update();
    });

    var zip = document.getElementById('zip'), note = document.getElementById('nearNote');
    document.getElementById('near').addEventListener('submit', function (e) {
      var code = zip.value.replace(/\D/g, ''), at = /^942/.test(code) ? [38.581, -121.494] : ZIPS[code];
      e.preventDefault();
      if (code.length === 5 && at) {
        zip.removeAttribute('aria-invalid');
        setLoc({ lat: at[0], lon: at[1], zip: code });
        update();
      } else {
        zip.setAttribute('aria-invalid', 'true');
        note.textContent = code.length === 5 ? code + ' isn’t covered yet. Try a Sacramento County zip.' : 'Enter a five-digit zip.';
        zip.focus();
      }
    });
    document.getElementById('geo').hidden = !navigator.geolocation;
    document.getElementById('geo').addEventListener('click', function () {
      note.textContent = 'Finding you…';
      navigator.geolocation.getCurrentPosition(function (pos) {
        setLoc({ lat: pos.coords.latitude, lon: pos.coords.longitude });
        update();
      }, function () { note.textContent = 'Location is unavailable. Try a zip code.'; }, { timeout: 8000 });
    });
  }

  all('[data-set]').forEach(function (b) {
    b.addEventListener('click', function () {
      var set = attr(b, 'set').split('=');
      delete state.env;
      delete state.free;
      if (set[1]) state[set[0]] = set[1];
      update();
    });
  });

  /* ---- Details ---- */
  function button(text, href) {
    var a = make('a', '', text);
    a.href = href;
    a.target = '_blank';
    a.rel = 'noopener';
    return a;
  }

  /* Google Calendar's own link. Times are the organiser's local times. Without
     an end time it holds one hour, as Google does; without a time, the day. */
  function calendarUrl(t, date, title, where) {
    var time = attr(t, 't').split('-'), day = date.replace(/-/g, ''), dates, h;
    if (time[0]) {
      h = +time[0].slice(0, 2);
      dates = day + 'T' + time[0].replace(':', '') + '00/' + day + 'T' +
        (time[1] || pad((h + 1) % 24) + time[0].slice(2)).replace(':', '') + '00';
    } else dates = day + '/' + plus(date, 1).replace(/-/g, '');
    return 'https://calendar.google.com/calendar/render?action=TEMPLATE&text=' + encodeURIComponent(title) +
      '&dates=' + dates + '&ctz=America/Los_Angeles&details=' +
      encodeURIComponent(t.querySelector('.more p').textContent + '\n\n' + t.querySelector('h3 a').href) +
      '&location=' + encodeURIComponent(where);
  }

  function share(b, t, title) {
    var url = location.origin + location.pathname + '#' + t.id;
    if (navigator.share) navigator.share({ title: title, url: url }).catch(function () {});
    else if (navigator.clipboard) navigator.clipboard.writeText(url).then(function () { b.textContent = 'Link copied'; }, function () {});
  }

  var opened = '', pushed = false;   /* whose details, and did opening them add a history entry? */

  function openTile(t, push) {
    var day = t.closest('.day'), date = day && attr(day, 'date');
    var title = t.querySelector('h3').textContent, img = t.querySelector('img');
    var pic = document.getElementById('dPic'), thumbs = document.getElementById('dThumbs');
    var body = document.getElementById('dBody'), buttons, where, b;

    document.getElementById('dTitle').textContent = title;
    pic.hidden = !img;
    if (img) pic.src = img.src;
    thumbs.textContent = '';
    attr(t, 'gallery').split(',').filter(String).forEach(function (src, i) {
      var th = make('button'), im = make('img');
      th.type = 'button';
      th.setAttribute('aria-label', 'Photo ' + (i + 1));
      im.src = src;
      im.alt = '';
      th.appendChild(im);
      th.addEventListener('click', function () { pic.src = im.src; });
      thumbs.appendChild(th);
    });

    body.textContent = '';
    if (date) body.appendChild(make('p', 'when', longDate(date) + ' · ' + t.querySelector('.plate').textContent));
    [].forEach.call(t.children, function (c) {
      if (!c.matches('.pic, .plate, h3')) body.appendChild(c.cloneNode(true));
    });
    buttons = body.querySelector('.acts');
    if (date) {
      where = t.querySelector('p').textContent;
      if (where.indexOf(attr(t, 'city')) < 0) where += ', ' + attr(t, 'city');
      buttons = make('div', 'acts');
      buttons.appendChild(button('Directions', 'https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent(where)));
      buttons.appendChild(button('Official listing', t.querySelector('h3 a').href));
      buttons.appendChild(button('Add to calendar', calendarUrl(t, date, title, where)));
      body.appendChild(buttons);
      body.appendChild(make('p', 'fine', 'Schedules change, so check the listing before you set out.'));
    }
    b = make('button', '', 'Share');
    b.type = 'button';
    b.addEventListener('click', function () { share(b, t, title); });
    buttons.appendChild(b);

    opened = t.id;
    pushed = push;
    if (push) history.pushState(null, '', '#' + t.id + (filtered() ? '?' + query() : ''));
    if (!details.open) details.showModal();
    details.scrollTop = 0;
  }

  if (details) {
    document.addEventListener('click', function (e) {
      var a = e.target.closest('.tile h3 a');
      if (!a || !a.closest('.tile').querySelector('.more') || e.metaKey || e.ctrlKey || e.shiftKey) return;
      e.preventDefault();
      openTile(a.closest('.tile'), true);
    });
    details.addEventListener('close', function () {
      if (pushed) {
        pushed = false;
        history.back();
      } else if (hashId() === opened) saveHash('');
    });
    all('dialog').forEach(function (d) {
      d.addEventListener('click', function (e) {
        if (e.target === d || e.target.closest('[data-close]')) d.close();
      });
    });
  }
  function hint() {
    if (details) all('.tile h3 a').forEach(function (a) { a.setAttribute('aria-haspopup', 'dialog'); });
  }

  /* The address can name a day (#2027-01-02, #today, #weekend) or something to
     open: #event=..., #place=... or a coming-up event's own name. */
  function hashId() { return decode(location.hash.slice(1)).split('?')[0]; }
  function fromHash() {
    var id = hashId(), t, day, name;
    var date = id === 'today' ? today : id === 'weekend' ? weekend() : id.replace(/^d-/, '');
    /* Closing a dialog lands here too. Redrawing then would lose the focus. */
    if (date !== picked && cells.some(function (c) { return c.href && attr(c, 'date') === date; })) pick(date);
    if (details && id) {
      if (calendar && /^event=/.test(id)) addLater();
      t = document.getElementById(id);
      if (!t && /^event=/.test(id)) {
        /* It has passed, or the link is to a weekly event: open the next one. */
        name = id.replace(/^event=(w\d|[\d-]{10})/, '');
        t = all('.day .tile').filter(function (x) { return x.id.slice(16) === name; })[0];
      }
      if (t && t.classList.contains('tile')) {
        day = t.closest('.day');
        if (day && attr(day, 'date') !== picked) pick(attr(day, 'date'));
        openTile(t, false);
        return;
      }
    }
    if (details && details.open) {
      pushed = false;
      details.close();
    }
  }

  /* ---- Classes ---- */
  function classes() {
    var cards = all('.class-card'), want = {}, n = 0;
    all('select[data-for]').forEach(function (s) { want[attr(s, 'for')] = s.value; });
    cards.forEach(function (c) {
      c.hidden = !!(want.sport && attr(c, 'sport') !== want.sport || want.city && attr(c, 'city') !== want.city);
      if (!c.hidden) n += 1;
    });
    function text(k) { return k + (k === 1 ? ' class' : ' classes'); }
    document.querySelector('#clTotal').textContent = text(n);
    document.querySelector('#clCount').textContent = n === cards.length ? 'Showing all ' + text(n) : 'Showing ' + n + ' of ' + text(cards.length);
    document.querySelector('#clEmpty').hidden = !!n;
  }

  if (document.querySelector('#clTotal')) {
    all('select[data-for]').forEach(function (s) { s.addEventListener('change', classes); });
    classes();
  }
  hint();
  render();
  fromHash();
  window.addEventListener('hashchange', fromHash);
  document.documentElement.className += ' on';
})();
