/* codepath interactive report.
 *
 * The graph starts collapsed at the entrypoints and grows only where you ask it
 * to. That is the whole performance strategy: the payload can describe tens of
 * thousands of functions while the DOM never holds more than a few hundred.
 */
(function () {
  "use strict";

  var DATA = window.__CODEPATH__;
  var N = DATA.nodes;
  var E = DATA.edges;
  var F = DATA.findings;
  var M = DATA.metrics;

  var NODE_W = 208, NODE_H = 46, COL_GAP = 84, ROW_GAP = 14;
  var MAX_VISIBLE = 420;

  // ---------------------------------------------------------------- graph
  var out = N.map(function () { return []; });
  var inn = N.map(function () { return []; });
  var edgeMeta = {};
  E.forEach(function (row) {
    var s = row[0], d = row[1];
    if (out[s].indexOf(d) < 0) out[s].push(d);
    if (inn[d].indexOf(s) < 0) inn[d].push(s);
    edgeMeta[s + ">" + d] = { line: row[2], conf: row.length > 3 ? row[3] : 1, kind: row.length > 4 ? row[4] : "call" };
  });

  // module-level aggregate, built once and reused by the module view
  var modules = DATA.modules;
  var modIndexOf = {};
  modules.forEach(function (m, i) { modIndexOf[m.id] = i; });
  var modOut = modules.map(function () { return []; });
  var modInn = modules.map(function () { return []; });
  E.forEach(function (row) {
    var a = modIndexOf[N[row[0]].module], b = modIndexOf[N[row[1]].module];
    if (a === undefined || b === undefined || a === b) return;
    if (modOut[a].indexOf(b) < 0) modOut[a].push(b);
    if (modInn[b].indexOf(a) < 0) modInn[b].push(a);
  });

  // ---------------------------------------------------------------- state
  var S = {
    level: "function",
    roots: new Set(),
    expanded: new Set(),
    selected: null,
    tab: "flow",
    query: "",
    showWeak: true,
    showTests: true,
    pos: new Map(),
    visible: new Set(),
    view: { x: 40, y: 40, k: 1 },
    capped: false
  };

  var $ = function (sel) { return document.querySelector(sel); };
  var svg = $("#graph");
  var gRoot = $("#gRoot");
  var gEdges = $("#gEdges");
  var gNodes = $("#gNodes");
  var tip = $("#tip");

  function adjOut(i) { return S.level === "module" ? modOut[i] : out[i]; }
  function adjIn(i) { return S.level === "module" ? modInn[i] : inn[i]; }
  function count() { return S.level === "module" ? modules.length : N.length; }

  function nodeOf(i) {
    if (S.level === "module") {
      var m = modules[i];
      return {
        name: m.id.split(".").pop() || m.id,
        qual: m.id,
        module: m.id,
        file: m.file,
        line: 1,
        kind: "module",
        loc: m.loc,
        cx: 0,
        doc: m.doc,
        _mod: m
      };
    }
    return N[i];
  }

  // --------------------------------------------------------------- helpers
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function label(n) {
    if (n.kind === "module") return String(n.module).split(".").pop() || n.module;
    return n.qual || n.name;
  }
  function ref(n) { return n.file + ":" + n.line; }
  function trunc(s, max) {
    s = String(s == null ? "" : s);
    return s.length > max ? s.slice(0, max - 1) + "…" : s;
  }
  function role(n) {
    if (n.dead) return "dead";
    if (n.entry) return "entry";
    if (n.stub) return "stub";
    if (n.eff && n.eff.length) return "eff";
    return "plain";
  }
  function plural(n, one, many) { return n + " " + (n === 1 ? one : (many || one + "s")); }

  function toast(msg) {
    var t = $("#toast");
    t.textContent = msg;
    t.classList.add("on");
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { t.classList.remove("on"); }, 1800);
  }

  function copy(text, what) {
    var done = function () { toast((what || "Copied") + " copied to clipboard"); };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, function () { fallbackCopy(text, done); });
    } else fallbackCopy(text, done);
  }
  function fallbackCopy(text, done) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); done(); } catch (e) { toast("Copy failed"); }
    document.body.removeChild(ta);
  }

  // ------------------------------------------------------------ visibility
  function computeVisible() {
    var vis = new Set();
    var stack = [];
    S.roots.forEach(function (i) { if (i < count()) stack.push(i); });
    S.capped = false;
    while (stack.length) {
      var i = stack.pop();
      if (vis.has(i)) continue;
      if (vis.size >= MAX_VISIBLE) { S.capped = true; break; }
      vis.add(i);
      if (S.expanded.has(i)) {
        var kids = adjOut(i);
        for (var k = 0; k < kids.length; k++) if (!vis.has(kids[k])) stack.push(kids[k]);
      }
    }
    S.visible = vis;
    return vis;
  }

  function hiddenChildren(i) {
    var kids = adjOut(i), h = 0;
    for (var k = 0; k < kids.length; k++) if (!S.visible.has(kids[k])) h++;
    return h;
  }

  // ---------------------------------------------------------------- layout
  function layout() {
    var vis = S.visible;
    var ids = Array.from(vis);
    if (!ids.length) { S.pos = new Map(); return; }

    var indeg = new Map();
    ids.forEach(function (i) { indeg.set(i, 0); });
    ids.forEach(function (i) {
      adjOut(i).forEach(function (c) { if (vis.has(c)) indeg.set(c, indeg.get(c) + 1); });
    });

    var queue = ids.filter(function (i) { return indeg.get(i) === 0; });
    if (!queue.length) queue = [ids[0]];
    var order = [], placed = new Set(queue);
    var rank = new Map();
    ids.forEach(function (i) { rank.set(i, 0); });

    var qi = 0;
    while (qi < queue.length) {
      var i = queue[qi++];
      order.push(i);
      adjOut(i).forEach(function (c) {
        if (!vis.has(c)) return;
        rank.set(c, Math.max(rank.get(c), rank.get(i) + 1));
        indeg.set(c, indeg.get(c) - 1);
        if (indeg.get(c) === 0 && !placed.has(c)) { placed.add(c); queue.push(c); }
      });
    }
    // nodes left over sit inside a cycle: rank them after their deepest parent
    ids.forEach(function (i) {
      if (placed.has(i)) return;
      var best = 0;
      adjIn(i).forEach(function (p) { if (vis.has(p)) best = Math.max(best, rank.get(p) + 1); });
      rank.set(i, best);
      placed.add(i);
      order.push(i);
    });

    var cols = new Map();
    ids.forEach(function (i) {
      var r = rank.get(i);
      if (!cols.has(r)) cols.set(r, []);
      cols.get(r).push(i);
    });
    var ranks = Array.from(cols.keys()).sort(function (a, b) { return a - b; });

    var pos = new Map();
    // two barycenter passes: parents pull children, then children pull parents
    for (var pass = 0; pass < 2; pass++) {
      var seq = pass === 0 ? ranks : ranks.slice().reverse();
      seq.forEach(function (r) {
        var col = cols.get(r);
        var want = col.map(function (i) {
          var refs = pass === 0 ? adjIn(i) : adjOut(i);
          var vals = [];
          refs.forEach(function (p) {
            if (vis.has(p) && pos.has(p)) vals.push(pos.get(p).y);
          });
          if (!vals.length && pos.has(i)) return { i: i, y: pos.get(i).y };
          if (!vals.length) return { i: i, y: 0 };
          var sum = 0;
          vals.forEach(function (v) { sum += v; });
          return { i: i, y: sum / vals.length };
        });
        want.sort(function (a, b) { return a.y - b.y; });
        var y = -Infinity;
        want.forEach(function (w) {
          y = Math.max(w.y, y + NODE_H + ROW_GAP);
          pos.set(w.i, { x: r * (NODE_W + COL_GAP), y: y });
        });
        // recentre the column on what it wanted, so columns do not drift down
        var drift = 0, n = want.length;
        if (n) {
          var sumWant = 0, sumGot = 0;
          want.forEach(function (w) { sumWant += w.y; sumGot += pos.get(w.i).y; });
          drift = (sumWant - sumGot) / n;
          want.forEach(function (w) { pos.get(w.i).y += drift; });
        }
      });
    }
    S.pos = pos;
  }

  // ---------------------------------------------------------------- render
  function svgEl(tag, attrs) {
    var el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (var k in attrs) if (attrs[k] != null) el.setAttribute(k, attrs[k]);
    return el;
  }

  function render() {
    computeVisible();
    layout();

    var vis = S.visible, pos = S.pos;
    var sel = S.selected;
    var near = null;
    if (sel != null && vis.has(sel)) {
      near = new Set([sel]);
      adjOut(sel).forEach(function (c) { near.add(c); });
      adjIn(sel).forEach(function (c) { near.add(c); });
    }

    var ef = document.createDocumentFragment();
    vis.forEach(function (i) {
      adjOut(i).forEach(function (c) {
        if (!vis.has(c)) return;
        var meta = S.level === "module" ? { conf: 1, kind: "call" } : (edgeMeta[i + ">" + c] || { conf: 1, kind: "call" });
        if (!S.showWeak && meta.conf < 0.7) return;
        var a = pos.get(i), b = pos.get(c);
        if (!a || !b) return;
        var x1 = a.x + NODE_W, y1 = a.y + NODE_H / 2;
        var x2 = b.x, y2 = b.y + NODE_H / 2;
        var dx = Math.max(34, Math.abs(x2 - x1) / 2);
        var cls = "edge";
        if (meta.conf < 0.7 || meta.kind === "decorator") cls += " weak";
        if (near) cls += (near.has(i) && near.has(c)) ? " hl" : " dim";
        ef.appendChild(svgEl("path", {
          d: "M" + x1 + "," + y1 + " C" + (x1 + dx) + "," + y1 + " " + (x2 - dx) + "," + y2 + " " + x2 + "," + y2,
          class: cls
        }));
      });
    });

    var nf = document.createDocumentFragment();
    vis.forEach(function (i) {
      var p = pos.get(i);
      if (!p) return;
      var n = nodeOf(i);
      var g = svgEl("g", {
        class: "node " + role(n) + (i === sel ? " sel" : "") + (near && !near.has(i) ? " dim" : ""),
        transform: "translate(" + p.x + "," + p.y + ")"
      });
      g.dataset.i = i;
      g.appendChild(svgEl("rect", { class: "box", width: NODE_W, height: NODE_H }));
      g.appendChild(svgEl("rect", {
        class: "kindbar", x: 0, y: 8, width: 3, height: NODE_H - 16,
        fill: roleColor(role(n))
      }));

      var t1 = svgEl("text", { x: 12, y: 18 });
      t1.textContent = trunc(label(n), 26);
      g.appendChild(t1);
      var t2 = svgEl("text", { x: 12, y: 33, class: "sub" });
      t2.textContent = trunc(subtitle(n, i), 30);
      g.appendChild(t2);

      var hidden = hiddenChildren(i);
      var kids = adjOut(i).length;
      if (kids > 0) {
        var open = S.expanded.has(i) && hidden === 0;
        var bg = svgEl("g", { class: "expander" });
        bg.appendChild(svgEl("rect", {
          class: "badge", x: NODE_W - 40, y: NODE_H / 2 - 11, width: 34, height: 22, rx: 11
        }));
        var bt = svgEl("text", { class: "badge-t", x: NODE_W - 23, y: NODE_H / 2 + 1 });
        bt.textContent = open ? "−" : "+" + (hidden || kids);
        bg.appendChild(bt);
        bg.dataset.expand = i;
        g.appendChild(bg);
      }
      nf.appendChild(g);
    });

    gEdges.textContent = "";
    gNodes.textContent = "";
    gEdges.appendChild(ef);
    gNodes.appendChild(nf);
    applyView();
    updateHint();
  }

  function subtitle(n, i) {
    if (S.level === "module") {
      var m = n._mod;
      return (m.fns ? m.fns.length : 0) + " fns · " + m.loc + " loc";
    }
    var bits = [];
    if (n.eff && n.eff.length) {
      var kinds = {};
      n.eff.forEach(function (e) { kinds[e.k] = 1; });
      bits.push(Object.keys(kinds).join("/"));
    }
    if (n.dead) bits.push("uncalled");
    if (n.stub) bits.push("stub");
    if (!bits.length) bits.push(n.module.split(".").pop());
    if (n.cx >= DATA.thresholds.complex) bits.push("cx " + n.cx);
    return bits.join(" · ");
  }

  function roleColor(r) {
    return { entry: "var(--s1)", eff: "var(--s3)", dead: "var(--crit)", stub: "var(--warn)", plain: "var(--axis)" }[r];
  }

  function applyView() {
    gRoot.setAttribute("transform",
      "translate(" + S.view.x + "," + S.view.y + ") scale(" + S.view.k + ")");
  }

  function updateHint() {
    var h = $("#hint");
    var total = count();
    var txt = S.visible.size + " of " + total + " " + (S.level === "module" ? "modules" : "nodes") + " shown";
    if (S.capped) txt += " · view capped at " + MAX_VISIBLE + ", collapse something to see more";
    else txt += " · click + to fan out, click a node for detail";
    h.textContent = txt;
  }

  function fit() {
    if (!S.pos.size) return;
    var minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    S.pos.forEach(function (p) {
      minX = Math.min(minX, p.x); minY = Math.min(minY, p.y);
      maxX = Math.max(maxX, p.x + NODE_W); maxY = Math.max(maxY, p.y + NODE_H);
    });
    var r = svg.getBoundingClientRect();
    var pad = 48;
    var k = Math.min((r.width - pad) / Math.max(1, maxX - minX), (r.height - pad) / Math.max(1, maxY - minY));
    k = Math.max(0.15, Math.min(1.4, k));
    S.view.k = k;
    S.view.x = (r.width - (maxX - minX) * k) / 2 - minX * k;
    S.view.y = (r.height - (maxY - minY) * k) / 2 - minY * k;
    applyView();
  }

  function centerOn(i) {
    var p = S.pos.get(i);
    if (!p) return;
    var r = svg.getBoundingClientRect();
    S.view.k = Math.max(S.view.k, 0.7);
    S.view.x = r.width / 2 - (p.x + NODE_W / 2) * S.view.k;
    S.view.y = r.height / 2 - (p.y + NODE_H / 2) * S.view.k;
    applyView();
  }

  // ------------------------------------------------------------ expansion
  function expand(i, depth) {
    depth = depth || 1;
    var frontier = [i];
    for (var d = 0; d < depth; d++) {
      var next = [];
      frontier.forEach(function (x) {
        S.expanded.add(x);
        adjOut(x).forEach(function (c) { next.push(c); });
      });
      if (!next.length) break;
      frontier = next;
    }
  }

  function collapse(i) {
    S.expanded.delete(i);
    // also collapse everything below, so re-expanding is predictable
    var stack = adjOut(i).slice(), seen = new Set();
    while (stack.length) {
      var x = stack.pop();
      if (seen.has(x)) continue;
      seen.add(x);
      if (S.expanded.has(x)) { S.expanded.delete(x); adjOut(x).forEach(function (c) { stack.push(c); }); }
    }
  }

  function toggle(i) {
    if (S.expanded.has(i) && hiddenChildren(i) === 0) collapse(i);
    else expand(i, 1);
    render();
  }

  function reveal(i) {
    if (!S.visible.has(i)) {
      // try to open a path from something already on screen
      var path = pathFromVisible(i);
      if (path) path.forEach(function (p) { S.expanded.add(p); });
      else S.roots.add(i);
    }
    S.selected = i;
    render();
    centerOn(i);
    renderDetail();
    renderList();
  }

  function pathFromVisible(target) {
    var seen = new Set([target]);
    var prev = new Map();
    var q = [target];
    while (q.length) {
      var cur = q.shift();
      if (S.visible.has(cur) && cur !== target) {
        var path = [], step = cur;
        while (step !== undefined && step !== target) { path.push(step); step = prev.get(step); }
        return path;
      }
      var parents = adjIn(cur);
      for (var k = 0; k < parents.length; k++) {
        var p = parents[k];
        if (seen.has(p)) continue;
        seen.add(p);
        prev.set(p, cur);
        q.push(p);
      }
      if (seen.size > 4000) break;
    }
    return null;
  }

  // --------------------------------------------------------------- detail
  function renderDetail() {
    var host = $("#detail");
    var main = $("#main");
    if (S.selected == null || !(S.selected < count())) {
      main.classList.remove("with-detail");
      host.innerHTML = "";
      return;
    }
    main.classList.add("with-detail");
    var i = S.selected;
    var n = nodeOf(i);
    var html = [];

    html.push('<header><h2>' + esc(label(n)) + "</h2>");
    html.push('<div class="where mono">' + esc(ref(n)) + "</div>");
    html.push('<div class="badges">');
    if (n.entry) html.push('<span class="badge info">entry · ' + esc(n.entry) + "</span>");
    if (n.dead) html.push('<span class="badge crit">uncalled · ' + esc(n.dead) + "</span>");
    if (n.async) html.push('<span class="badge">async</span>');
    if (n.stub) html.push('<span class="badge warn">stub</span>');
    if (n.test) html.push('<span class="badge">test</span>');
    if (n.override) html.push('<span class="badge">override</span>');
    if (n.cx >= DATA.thresholds.complex) html.push('<span class="badge warn">complexity ' + n.cx + "</span>");
    if (n.risks) html.push('<span class="badge crit">' + plural(n.risks.length, "risk") + "</span>");
    html.push("</div></header>");

    html.push('<div class="content">');
    if (n.sig) html.push('<div class="sec"><h3>Signature</h3><p class="mono">' + esc(n.sig) + "</p></div>");
    if (n.doc) html.push('<div class="sec"><h3>Docstring</h3><p>' + esc(n.doc) + "</p></div>");
    if (n.why) html.push('<div class="sec"><h3>Why it is flagged</h3><p>' + esc(n.why) + "</p></div>");

    html.push('<div class="sec"><h3>Numbers</h3><dl class="kv">');
    if (S.level === "module") {
      html.push("<dt>functions</dt><dd>" + (n._mod.fns ? n._mod.fns.length : 0) + "</dd>");
      html.push("<dt>lines</dt><dd>" + n.loc + "</dd>");
      html.push("<dt>imports</dt><dd>" + ((n._mod.deps || []).length) + "</dd>");
    } else {
      html.push("<dt>lines</dt><dd>" + n.loc + "</dd>");
      html.push("<dt>complexity</dt><dd>" + n.cx + "</dd>");
      html.push("<dt>called by</dt><dd>" + n.fanin + "</dd>");
      html.push("<dt>calls</dt><dd>" + n.fanout + "</dd>");
      if (n.sub) html.push("<dt>downstream</dt><dd>" + n.sub + "</dd>");
      if (n.depth != null) html.push("<dt>hops from a root</dt><dd>" + n.depth + "</dd>");
    }
    html.push("</dl></div>");

    if (n.routes) {
      html.push('<div class="sec"><h3>Exposed as</h3>');
      n.routes.forEach(function (r) {
        html.push('<div class="effect"><span class="k">' + esc(r.m) + '</span><span class="l mono">' +
          esc(r.p) + '</span><span class="ln">' + esc(r.f) + "</span></div>");
      });
      html.push("</div>");
    }

    if (n.eff) {
      html.push('<div class="sec"><h3>' + plural(n.eff.length, "external call") + "</h3>");
      n.eff.forEach(function (e) {
        html.push('<div class="effect"><span class="k">' + esc(e.k) + '</span><span class="l mono">' +
          esc(e.l) + (e.t ? ' <span class="ln">' + esc(e.t) + "</span>" : "") +
          '</span><span class="ln">:' + e.ln + "</span></div>");
      });
      html.push("</div>");
    }

    if (n.risks) {
      html.push('<div class="sec"><h3>Risk flags</h3>');
      n.risks.forEach(function (r) {
        html.push('<div class="effect"><span class="k">' + esc(r.s) + '</span><span class="l">' +
          esc(r.m) + '</span><span class="ln">:' + r.ln + "</span></div>");
      });
      html.push("</div>");
    }

    var callers = adjIn(i), callees = adjOut(i);
    html.push('<div class="sec"><h3>' + plural(callers.length, "caller") + "</h3>");
    if (!callers.length) html.push('<p style="color:var(--muted)">Nothing in this project calls it.</p>');
    callers.slice(0, 40).forEach(function (c) {
      html.push('<button class="linkbtn" data-goto="' + c + '">← ' + esc(label(nodeOf(c))) + "</button>");
    });
    html.push("</div>");

    html.push('<div class="sec"><h3>' + plural(callees.length, "call") + " out</h3>");
    if (!callees.length) html.push('<p style="color:var(--muted)">It is a leaf — no project calls out.</p>');
    callees.slice(0, 60).forEach(function (c) {
      html.push('<button class="linkbtn" data-goto="' + c + '">→ ' + esc(label(nodeOf(c))) + "</button>");
    });
    html.push("</div>");

    html.push('<div class="actions">');
    html.push('<button class="btn" data-act="fan1">Fan out 1</button>');
    html.push('<button class="btn" data-act="fan3">Fan out 3</button>');
    html.push('<button class="btn" data-act="isolate">Isolate</button>');
    html.push('<button class="btn" data-act="copyref">Copy ref</button>');
    html.push('<button class="btn primary" data-act="explain">Explain flow</button>');
    html.push("</div>");
    html.push('<div class="sec" id="explainBox" hidden><h3>Walkthrough <button class="btn" data-act="copyexplain" style="float:right;margin-top:-4px">Copy</button></h3><div class="explain" id="explainText"></div></div>');
    html.push("</div>");

    host.innerHTML = html.join("");
  }

  function explainText(i, depth) {
    var lines = [];
    var n = nodeOf(i);
    lines.push("# " + label(n));
    lines.push("");
    lines.push(ref(n) + (n.sig ? "  —  " + n.sig : ""));
    if (n.doc) lines.push("\n> " + n.doc);
    if (n.entry) lines.push("\nEntrypoint (" + n.entry + ").");
    if (n.dead) lines.push("\nNothing in this project calls this (" + n.dead + "): " + (n.why || ""));
    lines.push("\n## Flow\n");

    var seen = new Set();
    var budget = 90;
    (function walk(idx, d, prefix) {
      if (budget-- <= 0) return;
      var node = nodeOf(idx);
      var marks = [];
      if (node.async) marks.push("async");
      if (node.stub) marks.push("stub");
      if (node.dead) marks.push("uncalled elsewhere");
      lines.push(prefix + "- `" + label(node) + "` (" + ref(node) + ")" +
        (marks.length ? " _" + marks.join(", ") + "_" : ""));
      (node.eff || []).slice(0, 6).forEach(function (e) {
        lines.push(prefix + "  - **" + e.k + "** " + e.l + (e.t ? " → " + e.t : "") + " (line " + e.ln + ")");
      });
      (node.routes || []).forEach(function (r) {
        lines.push(prefix + "  - **exposed** " + r.m + " " + r.p + " (" + r.f + ")");
      });
      if (seen.has(idx)) { lines.push(prefix + "  - _(already described above)_"); return; }
      seen.add(idx);
      if (d >= depth) {
        var rest = adjOut(idx).length;
        if (rest) lines.push(prefix + "  - _… " + rest + " more call(s) below this depth_");
        return;
      }
      adjOut(idx).forEach(function (c) { walk(c, d + 1, prefix + "  "); });
    })(i, 0, "");

    var effs = {};
    (function collect(idx, d) {
      if (d > depth) return;
      var node = nodeOf(idx);
      (node.eff || []).forEach(function (e) { effs[e.p] = (effs[e.p] || 0) + 1; });
      adjOut(idx).forEach(function (c) { collect(c, d + 1); });
    })(i, 0);
    var keys = Object.keys(effs);
    if (keys.length) {
      lines.push("\n## Services this path touches\n");
      keys.forEach(function (k) { lines.push("- " + k + " (" + effs[k] + " call sites)"); });
    }
    return lines.join("\n");
  }

  // ----------------------------------------------------------- side lists
  var TABS = [
    { id: "flow", name: "Flow" },
    { id: "dead", name: "Uncalled" },
    { id: "api", name: "API" },
    { id: "routes", name: "Routes" },
    { id: "risks", name: "Risks" },
    { id: "hot", name: "Complex" },
    { id: "modules", name: "Modules" },
    { id: "issues", name: "Issues" }
  ];

  function tabCount(id) {
    switch (id) {
      case "flow": return DATA.entrypoints.filter(function (i) { return N[i].entry !== "import-time"; }).length;
      case "dead": return F.dead.length;
      case "api": return M.effects;
      case "routes": return M.routes;
      case "risks": return F.risks.length;
      case "hot": return F.hotspots.length;
      case "modules": return modules.length;
      case "issues": return F.islands.length + F.cycles.length + F.duplicates.length +
        F.orphan_modules.length + F.stubs.length + F.errors.length;
    }
    return 0;
  }

  function renderTabs() {
    var host = $("#tabs");
    host.innerHTML = TABS.map(function (t) {
      return '<button class="tab" role="tab" data-tab="' + t.id + '" aria-selected="' +
        (S.tab === t.id) + '">' + t.name + '<span class="n">' + tabCount(t.id) + "</span></button>";
    }).join("");
  }

  function match(text) {
    if (!S.query) return true;
    return String(text).toLowerCase().indexOf(S.query) >= 0;
  }

  function rowHTML(i, opts) {
    opts = opts || {};
    var n = N[i];
    return '<button class="row' + (S.selected === i && S.level === "function" ? " active" : "") +
      '" data-goto="' + i + '">' +
      '<span class="dot ' + (opts.dotClass || "") + '"></span>' +
      '<span class="body"><span class="name">' + esc(label(n)) + "</span>" +
      '<span class="meta">' + esc(opts.meta || (n.module + " · " + ref(n))) + "</span></span>" +
      (opts.tag ? '<span class="tag ' + (opts.tagClass || "") + '">' + esc(opts.tag) + "</span>" : "") +
      "</button>";
  }

  function searchResults() {
    // A query searches the whole project, not just the open tab — finding a
    // function by name is the most common reason to type anything here.
    var hits = [];
    for (var i = 0; i < N.length && hits.length < 250; i++) {
      var n = N[i];
      var hay = n.name + " " + n.qual + " " + n.module + " " + n.file;
      if (n.eff) for (var k = 0; k < n.eff.length; k++) hay += " " + n.eff[k].l;
      if (hay.toLowerCase().indexOf(S.query) >= 0) hits.push(i);
    }
    hits.sort(function (a, b) {
      var ea = String(N[a].name).toLowerCase() === S.query ? 0 : 1;
      var eb = String(N[b].name).toLowerCase() === S.query ? 0 : 1;
      return ea - eb || (N[b].fanin + N[b].cx) - (N[a].fanin + N[a].cx);
    });
    var h = ['<div class="group-title">' + hits.length + " matching function" +
      (hits.length === 1 ? "" : "s") + " · Esc clears</div>"];
    if (!hits.length) h.push('<div class="empty">Nothing matched “' + esc(S.query) + "”.</div>");
    hits.forEach(function (i) {
      var n = N[i];
      h.push(rowHTML(i, {
        dotClass: n.dead ? "crit" : (n.entry ? "s1" : (n.eff ? "s3" : "")),
        tag: n.dead ? n.dead : (n.entry ? "entry" : null),
        tagClass: n.dead || ""
      }));
    });
    var mods = modules.filter(function (m) { return m.id.toLowerCase().indexOf(S.query) >= 0; });
    if (mods.length) {
      h.push('<div class="group-title">' + mods.length + " matching modules</div>");
      mods.slice(0, 40).forEach(function (m) {
        h.push('<button class="row" data-module="' + modIndexOf[m.id] + '">' +
          '<span class="dot"></span><span class="body"><span class="name">' + esc(m.id) + "</span>" +
          '<span class="meta">' + esc(m.file) + " · " + (m.fns || []).length + " fns</span></span></button>");
      });
    }
    return h;
  }

  function renderList() {
    var host = $("#list");
    var h = [];
    var q = S.query;

    if (q && q.length >= 2) {
      host.innerHTML = searchResults().join("");
      return;
    }

    if (S.tab === "flow") {
      var entries = DATA.entrypoints.filter(function (i) { return N[i].entry !== "import-time"; });
      var groups = {};
      entries.forEach(function (i) {
        if (!match(label(N[i]) + " " + N[i].module + " " + N[i].entry)) return;
        (groups[N[i].entry] = groups[N[i].entry] || []).push(i);
      });
      var keys = Object.keys(groups).sort();
      if (!keys.length) h.push('<div class="empty">No entrypoints matched.<br>Try the Modules tab, or pass --entry to name one.</div>');
      keys.forEach(function (k) {
        h.push('<div class="group-title">' + esc(k) + " · " + groups[k].length + "</div>");
        groups[k].forEach(function (i) {
          h.push(rowHTML(i, { dotClass: "s1", tag: N[i].sub ? "↓" + N[i].sub : null }));
        });
      });
      var imports = DATA.entrypoints.filter(function (i) { return N[i].entry === "import-time"; });
      if (imports.length && !q) {
        h.push('<div class="group-title">module-level code · ' + imports.length + "</div>");
        imports.slice(0, 60).forEach(function (i) { h.push(rowHTML(i, {})); });
      }
    }

    else if (S.tab === "dead") {
      var byConf = { certain: [], likely: [], maybe: [] };
      F.dead.forEach(function (i) {
        if (!match(label(N[i]) + " " + N[i].module)) return;
        (byConf[N[i].dead] || byConf.likely).push(i);
      });
      var order = [
        ["certain", "Certain — private or internal, never called"],
        ["likely", "Likely — no caller found in this project"],
        ["maybe", "Maybe — public API, could be used by importers"]
      ];
      var any = false;
      order.forEach(function (pair) {
        var list = byConf[pair[0]];
        if (!list.length) return;
        any = true;
        h.push('<div class="group-title">' + esc(pair[1]) + " · " + list.length + "</div>");
        list.forEach(function (i) {
          h.push(rowHTML(i, {
            dotClass: pair[0] === "certain" ? "crit" : (pair[0] === "likely" ? "serious" : ""),
            tag: N[i].loc + " loc",
            tagClass: pair[0],
            meta: N[i].why || (N[i].module + " · " + ref(N[i]))
          }));
        });
      });
      if (!any) h.push('<div class="empty">No uncalled functions. Every function is reachable from an entrypoint.</div>');
    }

    else if (S.tab === "api") {
      var byProv = {};
      N.forEach(function (n, i) {
        (n.eff || []).forEach(function (e) {
          if (!match(e.l + " " + e.p + " " + label(n))) return;
          (byProv[e.p] = byProv[e.p] || []).push({ i: i, e: e });
        });
      });
      var provs = Object.keys(byProv).sort(function (a, b) { return byProv[b].length - byProv[a].length; });
      if (!provs.length) h.push('<div class="empty">No external calls detected.</div>');
      provs.forEach(function (p) {
        h.push('<div class="group-title">' + esc(p) + " · " + byProv[p].length + "</div>");
        byProv[p].slice(0, 80).forEach(function (rec) {
          h.push('<button class="row" data-goto="' + rec.i + '">' +
            '<span class="dot s3"></span><span class="body">' +
            '<span class="name mono">' + esc(rec.e.l) + (rec.e.t ? " " + esc(trunc(rec.e.t, 30)) : "") + "</span>" +
            '<span class="meta">' + esc(label(N[rec.i])) + " · " + esc(N[rec.i].file) + ":" + rec.e.ln + "</span>" +
            '</span><span class="tag">' + esc(rec.e.k) + "</span></button>");
        });
      });
    }

    else if (S.tab === "routes") {
      var rows = [];
      N.forEach(function (n, i) {
        (n.routes || []).forEach(function (r) {
          if (match(r.p + " " + r.m + " " + label(n))) rows.push({ i: i, r: r });
        });
      });
      if (!rows.length) h.push('<div class="empty">No routes, CLI commands, or tasks detected.</div>');
      rows.forEach(function (rec) {
        h.push('<button class="row" data-goto="' + rec.i + '">' +
          '<span class="dot s5"></span><span class="body">' +
          '<span class="name mono">' + esc(rec.r.m) + " " + esc(rec.r.p) + "</span>" +
          '<span class="meta">' + esc(label(N[rec.i])) + " · " + esc(ref(N[rec.i])) + "</span>" +
          '</span><span class="tag">' + esc(rec.r.f) + "</span></button>");
      });
    }

    else if (S.tab === "risks") {
      var seen = {};
      F.risks.forEach(function (r) {
        var n = N[r.n];
        if (!match(r.msg + " " + label(n))) return;
        (seen[r.code] = seen[r.code] || []).push(r);
      });
      var codes = Object.keys(seen);
      if (!codes.length) h.push('<div class="empty">No risk patterns matched.</div>');
      codes.forEach(function (code) {
        h.push('<div class="group-title">' + esc(code) + " · " + seen[code].length + "</div>");
        seen[code].forEach(function (r) {
          h.push('<button class="row" data-goto="' + r.n + '">' +
            '<span class="dot ' + (r.sev === "high" ? "crit" : "warn") + '"></span><span class="body">' +
            '<span class="name">' + esc(r.msg) + "</span>" +
            '<span class="meta">' + esc(label(N[r.n])) + " · " + esc(N[r.n].file) + ":" + r.line + "</span>" +
            '</span><span class="tag ' + esc(r.sev) + '">' + esc(r.sev) + "</span></button>");
        });
      });
    }

    else if (S.tab === "hot") {
      var list = F.hotspots.filter(function (i) { return match(label(N[i]) + " " + N[i].module); });
      if (!list.length) h.push('<div class="empty">Nothing matched.</div>');
      list.forEach(function (i) {
        h.push(rowHTML(i, { tag: "cx " + N[i].cx, tagClass: N[i].cx >= DATA.thresholds.complex ? "medium" : "low" }));
      });
      if (F.long.length) {
        h.push('<div class="group-title">Long functions (&gt; ' + DATA.thresholds.long + " lines)</div>");
        F.long.filter(function (i) { return match(label(N[i])); }).forEach(function (i) {
          h.push(rowHTML(i, { tag: N[i].loc + " loc" }));
        });
      }
    }

    else if (S.tab === "modules") {
      var list = modules.filter(function (m) { return match(m.id + " " + m.file); });
      if (!list.length) h.push('<div class="empty">No modules matched.</div>');
      list.forEach(function (m) {
        var idx = modIndexOf[m.id];
        var deadCount = (m.fns || []).filter(function (i) { return N[i].dead; }).length;
        h.push('<button class="row" data-module="' + idx + '">' +
          '<span class="dot ' + (deadCount ? "crit" : "") + '"></span><span class="body">' +
          '<span class="name">' + esc(m.id) + "</span>" +
          '<span class="meta">' + esc(m.file) + " · " + (m.fns || []).length + " fns" +
          (deadCount ? " · " + deadCount + " uncalled" : "") + "</span>" +
          '</span><span class="tag">' + m.loc + "</span></button>");
      });
    }

    else if (S.tab === "issues") {
      if (F.islands.length) {
        h.push('<div class="group-title">Dead clusters · ' + F.islands.length + "</div>");
        F.islands.forEach(function (c, ci) {
          var names = c.slice(0, 4).map(function (i) { return N[i].name; }).join(", ");
          if (!match(names + " " + N[c[0]].module)) return;
          h.push('<button class="row" data-cluster="' + ci + '">' +
            '<span class="dot crit"></span><span class="body">' +
            '<span class="name">' + esc(N[c[0]].module) + "</span>" +
            '<span class="meta">' + esc(names) + (c.length > 4 ? " +" + (c.length - 4) : "") + "</span>" +
            '</span><span class="tag certain">' + c.length + "</span></button>");
        });
      }
      if (F.cycles.length) {
        h.push('<div class="group-title">Call cycles · ' + F.cycles.length + "</div>");
        F.cycles.forEach(function (c, ci) {
          var names = c.slice(0, 4).map(function (i) { return N[i].name; }).join(" → ");
          if (!match(names)) return;
          h.push('<button class="row" data-cycle="' + ci + '">' +
            '<span class="dot warn"></span><span class="body">' +
            '<span class="name">' + esc(names) + "</span>" +
            '<span class="meta">' + esc(N[c[0]].module) + "</span>" +
            '</span><span class="tag medium">' + c.length + "</span></button>");
        });
      }
      if (F.stubs.length) {
        h.push('<div class="group-title">Stubs · ' + F.stubs.length + "</div>");
        F.stubs.filter(function (i) { return match(label(N[i])); }).forEach(function (i) {
          h.push(rowHTML(i, { dotClass: "warn", tag: "stub", tagClass: "medium" }));
        });
      }
      if (F.duplicates.length) {
        h.push('<div class="group-title">Possible duplicates · ' + F.duplicates.length + "</div>");
        F.duplicates.forEach(function (g) {
          if (!match(N[g[0]].name)) return;
          h.push('<div class="group-title" style="position:static;text-transform:none;letter-spacing:0">' +
            esc(N[g[0]].name) + "()</div>");
          g.forEach(function (i) { h.push(rowHTML(i, { dotClass: "warn" })); });
        });
      }
      if (F.orphan_modules.length) {
        h.push('<div class="group-title">Modules nothing imports · ' + F.orphan_modules.length + "</div>");
        F.orphan_modules.forEach(function (m) {
          if (!match(m)) return;
          var idx = modIndexOf[m];
          h.push('<button class="row" ' + (idx != null ? 'data-module="' + idx + '"' : "") + '>' +
            '<span class="dot crit"></span><span class="body"><span class="name">' + esc(m) + "</span>" +
            '<span class="meta">never imported, no main guard</span></span></button>');
        });
      }
      if (F.errors.length) {
        h.push('<div class="group-title">Files that failed to parse · ' + F.errors.length + "</div>");
        F.errors.forEach(function (e) {
          h.push('<div class="row"><span class="dot crit"></span><span class="body">' +
            '<span class="name">' + esc(e.file) + "</span>" +
            '<span class="meta">' + esc(e.error) + "</span></span></div>");
        });
      }
      if (!h.length) h.push('<div class="empty">No structural issues found.</div>');
    }

    host.innerHTML = h.join("") || '<div class="empty">Nothing matched.</div>';
  }

  // ----------------------------------------------------------- dashboard
  function renderDash() {
    var pct = M.reachable_pct;
    $("#heroValue").textContent = pct + "%";
    $("#heroBar").style.width = Math.max(2, pct) + "%";
    $("#heroBar").style.background = pct >= 80 ? "var(--good)" : (pct >= 50 ? "var(--warn)" : "var(--crit)");
    $("#heroSub").textContent = M.reachable + " of " + M.functions +
      " functions run from " + M.entrypoints + " entrypoints";

    var tiles = [
      { k: "functions", v: M.functions, t: "modules", d: "" },
      { k: "uncalled", v: M.dead, t: "dead", d: M.dead ? "crit" : "good", note: M.dead_loc + " lines" },
      { k: "dead clusters", v: M.islands, t: "issues", d: M.islands ? "crit" : "good" },
      { k: "external calls", v: M.effects, t: "api", d: "s3" },
      { k: "routes exposed", v: M.routes, t: "routes", d: "s5" },
      { k: "risk flags", v: M.risks, t: "risks", d: M.risks_high ? "crit" : (M.risks ? "warn" : "good") },
      { k: "call cycles", v: M.cycles, t: "issues", d: M.cycles ? "warn" : "good" },
      { k: "max complexity", v: M.max_complexity, t: "hot", d: M.max_complexity >= 20 ? "warn" : "" }
    ];
    $("#tiles").innerHTML = tiles.map(function (t) {
      return '<button class="tile" data-tab="' + t.t + '" title="' + esc(t.note || t.k) + '">' +
        '<span class="v"><span class="dot ' + (t.d || "") + '"></span>' + fmt(t.v) + "</span>" +
        '<span class="k">' + t.k + "</span></button>";
    }).join("");
  }

  function fmt(v) {
    if (typeof v !== "number") return v;
    if (v >= 1000000) return (v / 1000000).toFixed(1) + "M";
    if (v >= 10000) return (v / 1000).toFixed(1) + "K";
    return String(v);
  }

  // ------------------------------------------------------------- wiring
  function setTab(id) {
    S.tab = id;
    renderTabs();
    renderList();
  }

  function initRoots() {
    S.roots = new Set();
    S.expanded = new Set();
    if (S.level === "module") {
      var ranked = modules.map(function (m, i) { return i; }).sort(function (a, b) {
        return (modInn[a].length - modOut[a].length) - (modInn[b].length - modOut[b].length);
      });
      ranked.slice(0, 14).forEach(function (i) { S.roots.add(i); });
      S.roots.forEach(function (i) { S.expanded.add(i); });
      return;
    }
    var entries = DATA.entrypoints.filter(function (i) { return N[i].entry !== "import-time"; });
    if (!entries.length) entries = DATA.entrypoints.slice();
    if (!entries.length) {
      entries = N.map(function (n, i) { return i; })
        .sort(function (a, b) { return (N[b].fanout + N[b].cx) - (N[a].fanout + N[a].cx); })
        .slice(0, 10);
    }
    entries.slice(0, 14).forEach(function (i) { S.roots.add(i); });
    var budget = 60;
    S.roots.forEach(function (i) {
      if (budget > 0) { S.expanded.add(i); budget -= adjOut(i).length || 1; }
    });
  }

  svg.addEventListener("click", function (ev) {
    var expander = ev.target.closest ? ev.target.closest("[data-expand]") : null;
    if (expander) {
      toggle(parseInt(expander.dataset.expand, 10));
      return;
    }
    var g = ev.target.closest ? ev.target.closest(".node") : null;
    if (g) {
      S.selected = parseInt(g.dataset.i, 10);
      render();
      renderDetail();
      renderList();
    } else if (!S._dragged) {
      S.selected = null;
      render();
      renderDetail();
    }
  });

  svg.addEventListener("dblclick", function (ev) {
    var g = ev.target.closest ? ev.target.closest(".node") : null;
    if (g) toggle(parseInt(g.dataset.i, 10));
  });

  svg.addEventListener("mousemove", function (ev) {
    var g = ev.target.closest ? ev.target.closest(".node") : null;
    if (!g) { tip.classList.remove("on"); return; }
    var n = nodeOf(parseInt(g.dataset.i, 10));
    tip.innerHTML = '<div class="t">' + esc(label(n)) + '</div><div class="d">' + esc(ref(n)) +
      (n.doc ? "<br>" + esc(trunc(n.doc, 140)) : "") + "</div>";
    var r = svg.getBoundingClientRect();
    tip.style.left = Math.min(ev.clientX - r.left + 14, r.width - 330) + "px";
    tip.style.top = (ev.clientY - r.top + 14) + "px";
    tip.classList.add("on");
  });
  svg.addEventListener("mouseleave", function () { tip.classList.remove("on"); });

  var drag = null;
  svg.addEventListener("mousedown", function (ev) {
    if (ev.button !== 0) return;
    drag = { x: ev.clientX, y: ev.clientY, vx: S.view.x, vy: S.view.y };
    S._dragged = false;
    svg.classList.add("panning");
  });
  window.addEventListener("mousemove", function (ev) {
    if (!drag) return;
    var dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
    if (Math.abs(dx) + Math.abs(dy) > 3) S._dragged = true;
    S.view.x = drag.vx + dx;
    S.view.y = drag.vy + dy;
    applyView();
  });
  window.addEventListener("mouseup", function () {
    drag = null;
    svg.classList.remove("panning");
    setTimeout(function () { S._dragged = false; }, 0);
  });

  svg.addEventListener("wheel", function (ev) {
    ev.preventDefault();
    var r = svg.getBoundingClientRect();
    var mx = ev.clientX - r.left, my = ev.clientY - r.top;
    var factor = Math.exp(-ev.deltaY * 0.0015);
    var k = Math.max(0.12, Math.min(2.6, S.view.k * factor));
    S.view.x = mx - (mx - S.view.x) * (k / S.view.k);
    S.view.y = my - (my - S.view.y) * (k / S.view.k);
    S.view.k = k;
    applyView();
  }, { passive: false });

  document.addEventListener("click", function (ev) {
    var t = ev.target.closest ? ev.target.closest("[data-tab],[data-goto],[data-act],[data-module],[data-cluster],[data-cycle],[data-cmd]") : null;
    if (!t) return;

    if (t.dataset.tab) { setTab(t.dataset.tab); return; }

    if (t.dataset.goto != null) {
      var i = parseInt(t.dataset.goto, 10);
      if (S.level === "module") { S.level = "function"; initRoots(); syncLevelButtons(); }
      reveal(i);
      return;
    }

    if (t.dataset.module != null) {
      var mi = parseInt(t.dataset.module, 10);
      if (S.level === "module") { reveal(mi); return; }
      var fns = modules[mi].fns || [];
      if (!fns.length) { toast("That module has no analyzed functions"); return; }
      S.roots = new Set(fns.slice(0, 30));
      S.expanded = new Set();
      S.selected = fns[0];
      render(); fit(); renderDetail();
      toast("Showing " + modules[mi].id);
      return;
    }

    if (t.dataset.cluster != null) {
      var cl = F.islands[parseInt(t.dataset.cluster, 10)];
      S.roots = new Set(cl);
      S.expanded = new Set(cl);
      S.selected = cl[0];
      render(); fit(); renderDetail();
      toast("Showing a cluster of " + cl.length + " uncalled functions");
      return;
    }

    if (t.dataset.cycle != null) {
      var cy = F.cycles[parseInt(t.dataset.cycle, 10)];
      S.roots = new Set(cy);
      S.expanded = new Set(cy);
      S.selected = cy[0];
      render(); fit(); renderDetail();
      toast("Showing a cycle of " + cy.length + " functions");
      return;
    }

    var act = t.dataset.act || t.dataset.cmd;
    if (!act) return;
    switch (act) {
      case "fan1": expand(S.selected, 1); render(); break;
      case "fan3": expand(S.selected, 3); render(); fit(); break;
      case "isolate":
        S.roots = new Set([S.selected]);
        S.expanded = new Set([S.selected]);
        render(); fit();
        break;
      case "copyref": copy(ref(nodeOf(S.selected)), "Location"); break;
      case "explain": {
        var box = $("#explainBox");
        box.hidden = false;
        $("#explainText").textContent = explainText(S.selected, 3);
        box.scrollIntoView({ behavior: "smooth", block: "nearest" });
        break;
      }
      case "copyexplain": copy($("#explainText").textContent, "Walkthrough"); break;
      case "fit": fit(); break;
      case "zoomin": S.view.k = Math.min(2.6, S.view.k * 1.25); applyView(); break;
      case "zoomout": S.view.k = Math.max(0.12, S.view.k / 1.25); applyView(); break;
      case "reset": initRoots(); S.selected = null; render(); fit(); renderDetail(); break;
      case "expandall": {
        var added = 0;
        S.visible.forEach(function (i) { if (added < 200) { S.expanded.add(i); added++; } });
        render(); fit();
        break;
      }
      case "collapseall": S.expanded = new Set(); render(); fit(); break;
      case "level-function":
      case "level-module":
        S.level = act === "level-module" ? "module" : "function";
        S.selected = null;
        initRoots(); syncLevelButtons(); render(); fit(); renderDetail();
        break;
      case "weak":
        S.showWeak = !S.showWeak;
        t.setAttribute("aria-pressed", String(S.showWeak));
        render();
        break;
      case "showdead": {
        var dead = F.dead.slice(0, 80);
        if (!dead.length) { toast("No uncalled functions to show"); break; }
        dead.forEach(function (i) { S.roots.add(i); });
        render(); fit();
        toast("Added " + dead.length + " uncalled functions to the canvas");
        break;
      }
      case "theme": {
        var cur = document.documentElement.getAttribute("data-theme");
        var next = cur === "dark" ? "light" : (cur === "light" ? "dark" : (matchMedia("(prefers-color-scheme: dark)").matches ? "light" : "dark"));
        document.documentElement.setAttribute("data-theme", next);
        try { localStorage.setItem("codepath-theme", next); } catch (e) {}
        break;
      }
      case "copymd": copy(buildSummary(), "Summary"); break;
    }
  });

  function syncLevelButtons() {
    document.querySelectorAll("[data-cmd^='level-']").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.dataset.cmd === "level-" + S.level));
    });
  }

  function buildSummary() {
    var l = [];
    l.push("# " + DATA.meta.root);
    l.push("");
    l.push("- " + M.files + " files, " + M.loc + " lines, " + M.functions + " functions");
    l.push("- " + M.reachable + "/" + M.functions + " reachable (" + M.reachable_pct + "%) from " + M.entrypoints + " entrypoints");
    l.push("- " + M.dead + " uncalled functions covering " + M.dead_loc + " lines");
    l.push("- " + M.effects + " external call sites, " + M.routes + " routes, " + M.risks + " risk flags");
    if (F.dead.length) {
      l.push("\n## Uncalled functions\n");
      F.dead.slice(0, 40).forEach(function (i) {
        l.push("- `" + label(N[i]) + "` (" + N[i].dead + ") — " + ref(N[i]) + " — " + (N[i].why || ""));
      });
    }
    return l.join("\n");
  }

  $("#q").addEventListener("input", function (ev) {
    S.query = ev.target.value.trim().toLowerCase();
    renderList();
  });

  document.addEventListener("keydown", function (ev) {
    if (ev.target.tagName === "INPUT") {
      if (ev.key === "Escape") { ev.target.value = ""; S.query = ""; renderList(); ev.target.blur(); }
      return;
    }
    if (ev.key === "/") { ev.preventDefault(); $("#q").focus(); }
    else if (ev.key === "f") fit();
    else if (ev.key === "e" && S.selected != null) { expand(S.selected, 1); render(); }
    else if (ev.key === "Escape") { S.selected = null; render(); renderDetail(); }
  });

  window.addEventListener("resize", function () {
    clearTimeout(window.__cpR);
    window.__cpR = setTimeout(fit, 200);
  });

  // ------------------------------------------------------------------ go
  try {
    var saved = localStorage.getItem("codepath-theme");
    if (saved) document.documentElement.setAttribute("data-theme", saved);
  } catch (e) {}

  renderDash();
  renderTabs();
  renderList();
  initRoots();
  syncLevelButtons();
  render();
  fit();
})();
