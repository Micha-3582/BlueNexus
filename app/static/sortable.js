/* Gemeinsame Sortierung fuer ALLE Listen und Kacheln der App (Swap-Effekt): ganze Karte greifen und an die neue Stelle ziehen.
 *
 *   sortableList(container, { item, idOf, url, onDone, canStart, setActive, skip })
 *     container   Element oder ID der Liste (wird nur einmal angebunden; neu gezeichneter Inhalt funktioniert weiter)
 *     item        CSS-Selektor der direkten Kinder, die sortiert werden (Standard: alle Kinder mit data-sort-id)
 *     idOf        el -> ID (Standard: el.dataset.sortId)
 *     url         optional: POST {ids: [...]} an diese Adresse, sobald losgelassen wird
 *     onDone      optional: onDone(ids) nach dem Loslassen
 *     canStart    optional: () => false sperrt das Sortieren zeitweise
 *     setActive   optional: setActive(true/false), z. B. um das automatische Neuzeichnen waehrend des Ziehens anzuhalten
 *     skip        optional: weitere Selektoren, auf denen nicht gegriffen wird
 *     gapClass    optional: el -> zusaetzliche Klassen fuer den gestrichelten Platz (z. B. damit er im Raster so breit ist wie die Karte)
 *
 * Lang druecken (~0,35 s), mit der Maus genuegt auch gleich ziehen. Ein kurzer Klick bedient weiter den Knopf.
 * Die Karte schwebt mit (in Listen nur senkrecht, in Kachelfeldern frei), ein gestrichelter Platz zeigt das Ziel,
 * die anderen ruecken weich zur Seite. Solange eine Karte gehalten wird, wird das Neuzeichnen der Liste (innerHTML, z. B. durch
 * das regelmaessige Nachladen) zurueckgehalten und erst nach dem Loslassen nachgeholt.
 */
(function () {
  if (window.sortableList) return;
  var HOLD_MS = 350, TOLERANCE = 6, EDGE = 80, STEP = 12;
  var style = document.createElement('style');
  style.textContent = 'html.sorting,html.sorting *{cursor:grabbing!important;overflow-anchor:none!important;-webkit-user-select:none!important;user-select:none!important}' +
    '.sort-float{position:fixed!important;z-index:1500!important;margin:0!important;box-sizing:border-box!important;pointer-events:none;transition:none!important;' +
    'transform:scale(1.025)!important;box-shadow:0 18px 40px rgba(0,0,0,.6)!important;border-color:var(--accent-t,#4b9be6)!important;background:var(--card2,#252a30)!important;opacity:.97!important}' +
    '.sort-float.sort-drop{transition:left .14s ease-out,top .14s ease-out,transform .14s!important;transform:none!important}' +
    '.sort-gap{border:2px dashed var(--accent-t,#4b9be6);border-radius:12px;background:rgba(75,155,230,.12);box-sizing:border-box}';
  document.head.appendChild(style);

  var NOGRAB = 'input,select,textarea,[contenteditable],.no-sort,.edit-panel';

  window.sortableList = function (container, opts) {
    var box = typeof container === 'string' ? document.getElementById(container) : container;
    if (!box || box.dataset.sortableBound) return;
    box.dataset.sortableBound = '1';
    opts = opts || {};
    var idOf = opts.idOf || function (el) { return el.dataset.sortId; };
    var isItem = function (el) { return opts.item ? el.matches(opts.item) : el.dataset.sortId !== undefined; };
    var all = function () { return Array.prototype.filter.call(box.children, isItem); };
    var order = function () { return all().map(idOf); };
    var setActive = opts.setActive || function () {};
    var press = null, drag = null, held = null;

    /* Neuzeichnen zurueckhalten: innerHTML der Liste und ihrer Eltern wird nur gemerkt, solange die Karte gehalten wird. */
    function freeze() {
      var desc = Object.getOwnPropertyDescriptor(Element.prototype, 'innerHTML');
      held = [];
      for (var n = box; n && n !== document.body; n = n.parentElement) {
        (function (node) {
          var rec = { node: node, html: null };
          Object.defineProperty(node, 'innerHTML', { configurable: true, get: function () { return desc.get.call(node); }, set: function (v) { rec.html = v; } });
          held.push(rec);
        })(n);
      }
    }
    /* ids: neue Reihenfolge nach dem Verschieben (sonst null). Gemerkter Inhalt wird nachgeholt, ohne die neue Reihenfolge zu verlieren. */
    function thaw(ids) {
      if (!held) return;
      var list = held; held = null;
      list.forEach(function (rec) { delete rec.node.innerHTML; });
      for (var i = list.length - 1; i >= 0; i--) {              // aeusserstes Element zuerst
        var rec = list[i];
        if (rec.html === null || (ids && rec.node !== box)) continue;
        rec.node.innerHTML = rec.html;
        if (ids) {
          var byId = new Map(all().map(function (el) { return [idOf(el), el]; }));
          ids.forEach(function (id) { if (byId.has(id)) box.appendChild(byId.get(id)); });
        }
        return;
      }
    }

    function cancelPress() {
      if (!press) return;
      clearTimeout(press.timer); press = null;
      if (!drag) { thaw(null); setActive(false); }
    }
    function unlisten() {
      document.removeEventListener('pointermove', move, true);
      document.removeEventListener('pointerup', end, true);
      document.removeEventListener('pointercancel', end, true);
      document.removeEventListener('touchmove', holdPage, true);
    }
    function holdPage(ev) { if (drag && ev.cancelable) ev.preventDefault(); }
    function lost() { return drag.gap.parentElement !== box || drag.el.parentElement !== box; }   // Liste neu gezeichnet

    function restore(el, css) { el.classList.remove('sort-float', 'sort-drop'); if (css === null) el.removeAttribute('style'); else el.setAttribute('style', css); }
    function finish() {
      clearInterval(drag.scroller);
      restore(drag.el, drag.css);
      drag.gap.remove();
      var before = drag.before, ids = order(), moved = ids.join() !== before;
      drag = null;
      document.documentElement.classList.remove('sorting');
      thaw(moved ? ids : null);
      setActive(false);
      return moved ? ids : null;
    }
    function abort() { unlisten(); if (drag) finish(); }

    function begin() {
      var el = press.el, x = press.x, y = press.y;
      clearTimeout(press.timer); press = null;
      if (el.parentElement !== box) { unlisten(); thaw(null); setActive(false); return; }
      var rect = el.getBoundingClientRect(), gap = document.createElement('div');
      var grid = all().some(function (o) {
        var r = o.getBoundingClientRect();
        return o !== el && Math.abs(r.top - rect.top) < 4 && Math.abs(r.left - rect.left) > 4;
      });
      gap.className = 'sort-gap' + (opts.gapClass ? ' ' + (opts.gapClass(el) || '') : '');
      gap.style.height = rect.height + 'px';
      drag = { el: el, gap: gap, css: el.getAttribute('style'), before: order().join(), grid: grid, left: rect.left,
               dx: x - rect.left, dy: y - rect.top, x: x, y: y };
      if (window.getSelection) window.getSelection().removeAllRanges();
      document.documentElement.classList.add('sorting');     // zuerst: der Browser soll die Seite nicht nachruecken
      box.insertBefore(gap, el);
      el.classList.add('sort-float');
      el.style.width = rect.width + 'px'; el.style.height = rect.height + 'px'; el.style.left = '0px'; el.style.top = '0px';
      var zero = el.getBoundingClientRect();                  // falls ein Elternelement "fixed" verschiebt
      drag.zero = { x: zero.left + (zero.width - rect.width) / 2, y: zero.top + (zero.height - rect.height) / 2 };
      follow();
      if (navigator.vibrate) navigator.vibrate(15);
      drag.scroller = setInterval(function () {               // am oberen/unteren Rand mitscrollen
        if (!drag || drag.done) return;
        if (lost()) { abort(); return; }
        var by = drag.y < EDGE ? -STEP : drag.y > window.innerHeight - EDGE ? STEP : 0;
        if (by) { window.scrollBy(0, by); place(); }
      }, 20);
    }

    function follow() {
      drag.el.style.left = ((drag.grid ? drag.x - drag.dx : drag.left) - drag.zero.x) + 'px';
      drag.el.style.top = (drag.y - drag.dy - drag.zero.y) + 'px';
    }

    function shift(el) { var t = getComputedStyle(el).transform; return t && t !== 'none' ? new DOMMatrix(t) : { m41: 0, m42: 0 }; }

    /* Der freie Platz wandert dorthin, wo die schwebende Karte steht. */
    function place() {
      var el = drag.el, gap = drag.gap, others = all().filter(function (o) { return o !== el; });
      var follows = function (o) { return !!(gap.compareDocumentPosition(o) & Node.DOCUMENT_POSITION_FOLLOWING); };
      var next, current = others.find(follows);
      if (drag.grid) {                                        // Kacheln: die Kachel unter dem Zeiger macht Platz
        var over = others.find(function (o) {
          var r = o.getBoundingClientRect(), m = shift(o), left = r.left - m.m41, top = r.top - m.m42;
          return drag.x >= left && drag.x <= left + r.width && drag.y >= top && drag.y <= top + r.height;
        });
        if (!over) return;
        next = follows(over) ? others[others.indexOf(over) + 1] : over;
      } else {
        var middle = drag.y - drag.dy + el.offsetHeight / 2;
        next = others.find(function (o) { var r = o.getBoundingClientRect(); return middle < r.top - shift(o).m42 + r.height / 2; });
      }
      if (next === current) return;
      var from = others.map(function (o) { return o.getBoundingClientRect(); });
      if (next) box.insertBefore(gap, next); else if (others.length) box.insertBefore(gap, others[others.length - 1].nextSibling); else box.appendChild(gap);
      others.forEach(function (o, i) {                        // weich nachruecken
        if (!o.animate) return;
        o.getAnimations().forEach(function (a) { a.cancel(); });
        var to = o.getBoundingClientRect(), x = from[i].left - to.left, y = from[i].top - to.top;
        if (x || y) o.animate([{ transform: 'translate(' + x + 'px,' + y + 'px)' }, { transform: 'none' }], { duration: 170, easing: 'ease-out' });
      });
    }

    function move(ev) {
      if (press) {
        var far = Math.abs(ev.clientX - press.x) > TOLERANCE || Math.abs(ev.clientY - press.y) > TOLERANCE;
        if (far && press.mouse) begin();
        else if (far) { cancelPress(); unlisten(); }          // am Handy ist das Wischen Scrollen
      }
      if (!drag || drag.done) return;
      ev.preventDefault();
      if (lost()) { abort(); return; }
      drag.x = ev.clientX; drag.y = ev.clientY;
      follow();
      place();
    }

    function end(ev) {
      cancelPress();
      unlisten();
      if (!drag || drag.done) return;
      if (lost()) { finish(); return; }
      if (ev.type === 'pointerup') { drag.x = ev.clientX; drag.y = ev.clientY; follow(); place(); }   // letzte Position zaehlt
      drag.done = true;
      clearInterval(drag.scroller);
      var swallow = function (e) { e.preventDefault(); e.stopPropagation(); };    // das Loslassen loest keinen Knopf aus
      document.addEventListener('click', swallow, true);
      setTimeout(function () { document.removeEventListener('click', swallow, true); }, 60);
      var to = drag.gap.getBoundingClientRect();
      drag.el.classList.add('sort-drop');
      drag.el.style.left = (to.left - drag.zero.x) + 'px';
      drag.el.style.top = (to.top - drag.zero.y) + 'px';
      setTimeout(function () {
        if (lost()) { finish(); return; }
        box.insertBefore(drag.el, drag.gap);
        var ids = finish();
        if (!ids) return;
        if (opts.url) {
          fetch(opts.url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids: ids }) })
            .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok) throw new Error(j.error || ('Fehler ' + r.status)); }); })
            .then(function () { if (window.savedToast) window.savedToast('Reihenfolge gespeichert ✓'); })
            .catch(function (e) { if (window.shellyMsg) window.shellyMsg(e.message, true); });
        }
        if (opts.onDone) opts.onDone(ids);
      }, 150);
    }

    // Zeigt der Klick auf den Rollbalken eines Elements (waagerecht oder senkrecht)? Dann soll nur gescrollt, nie verschoben werden.
    function onScrollbar(e) {
      for (var n = e.target; n && n.nodeType === 1; n = n.parentNode) {
        var cs = getComputedStyle(n), r = n.getBoundingClientRect();
        var bx = parseFloat(cs.borderLeftWidth) + parseFloat(cs.borderRightWidth), by = parseFloat(cs.borderTopWidth) + parseFloat(cs.borderBottomWidth);
        var barH = n.offsetHeight - n.clientHeight - by, barW = n.offsetWidth - n.clientWidth - bx;
        if (barH > 0 && /auto|scroll|overlay/.test(cs.overflowX) && e.clientY >= r.bottom - parseFloat(cs.borderBottomWidth) - barH) return true;
        if (barW > 0 && /auto|scroll|overlay/.test(cs.overflowY)) {
          var rtl = cs.direction === 'rtl';
          if (rtl ? e.clientX <= r.left + parseFloat(cs.borderLeftWidth) + barW : e.clientX >= r.right - parseFloat(cs.borderRightWidth) - barW) return true;
        }
        if (n === box) break;
      }
      return false;
    }

    box.addEventListener('pointerdown', function (e) {
      if (drag || e.button > 0 || e._sortTaken) return;
      if (e.pointerType === 'mouse' && onScrollbar(e)) return;       // verschachtelte Listen: die innere gewinnt
      var el = all().find(function (it) { return it.contains(e.target); });
      if (!el || e.target.closest(NOGRAB) || (opts.skip && e.target.closest(opts.skip))) return;
      if (opts.canStart && !opts.canStart(el)) return;
      e._sortTaken = true;
      cancelPress();
      setActive(true);
      freeze();
      press = { el: el, x: e.clientX, y: e.clientY, mouse: e.pointerType === 'mouse', timer: setTimeout(begin, HOLD_MS) };
      document.addEventListener('pointermove', move, true);
      document.addEventListener('pointerup', end, true);
      document.addEventListener('pointercancel', end, true);
      document.addEventListener('touchmove', holdPage, { capture: true, passive: false });
    });
    box.addEventListener('contextmenu', function (e) { if (press || drag) e.preventDefault(); });
    box.addEventListener('dragstart', function (e) { if (press || drag) e.preventDefault(); });
  };
})();
