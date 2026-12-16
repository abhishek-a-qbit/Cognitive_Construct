/* Her whiteboard — a panel she writes on while explaining.
 *
 * Ops arrive from the workspace's whiteboard channel (100×100 coordinate
 * space, y down). SVG layer for shapes/plots, HTML layer for text and
 * KaTeX equations. Elements appear in sequence with a small stagger —
 * the feeling of watching her write, not a slide deck.
 */

const Whiteboard = (() => {
  let panel, svg, htmlLayer, visible = false;

  function init() {
    panel = document.getElementById('whiteboard');
    if (!panel) return;
    svg = document.getElementById('wb-svg');
    htmlLayer = document.getElementById('wb-html');
    document.getElementById('wb-close').addEventListener('click', () => show(false));
    document.getElementById('wb-open').addEventListener('click', () => show(true));

    const minBtn = document.getElementById('wb-min');
    minBtn.addEventListener('click', () => {
      const minimized = panel.classList.toggle('minimized');
      minBtn.textContent = minimized ? '□' : '—';
      minBtn.title = minimized ? 'restore' : 'minimize';
    });

    const expBtn = document.getElementById('wb-expand');
    expBtn.addEventListener('click', () => {
      const expanded = panel.classList.toggle('expanded');
      expBtn.textContent = expanded ? '⤡' : '⤢';
      expBtn.title = expanded ? 'shrink' : 'expand';
    });
  }

  function show(v) {
    visible = v;
    panel.classList.toggle('visible', v);
    document.getElementById('wb-open').classList.toggle('hidden', v);
  }

  function clear() {
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    htmlLayer.innerHTML = '';
  }

  const NS = 'http://www.w3.org/2000/svg';
  function el(tag, attrs) {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    return e;
  }

  // Plot expressions come from model output, so they are untrusted input.
  // Strict whitelist tokenizer: numbers, x, arithmetic, parentheses, commas
  // and known math names ONLY. Anything else rejects the whole expression —
  // nothing outside this vocabulary can ever reach the Function constructor.
  const MATH_NAMES = {
    sin: 'Math.sin', cos: 'Math.cos', tan: 'Math.tan', exp: 'Math.exp',
    log: 'Math.log', ln: 'Math.log', sqrt: 'Math.sqrt', abs: 'Math.abs',
    asin: 'Math.asin', acos: 'Math.acos', atan: 'Math.atan',
    sinh: 'Math.sinh', cosh: 'Math.cosh', tanh: 'Math.tanh',
    floor: 'Math.floor', ceil: 'Math.ceil', min: 'Math.min', max: 'Math.max',
    pow: 'Math.pow', pi: 'Math.PI', e: 'Math.E', x: 'x',
  };
  const TOKEN = /\s*(?:(\d+\.?\d*(?:e[+-]?\d+)?|\.\d+)|([a-z]+)|(\*\*|[-+*/^(),]))/gy;

  function compileExpr(expr) {
    const src = String(expr).toLowerCase().trim();
    if (!src || src.length > 200) return null;
    let out = '', pos = 0, depth = 0;
    let prev = 'start'; // 'value' | 'func' | 'op' | 'pow' | 'start'
    // "2x", "3(x+1)", "x sin(x)" — humans and models write implicit products
    const implicit = () => { if (prev === 'value') out += '*'; };
    while (pos < src.length) {
      TOKEN.lastIndex = pos;
      const m = TOKEN.exec(src);
      if (!m) {
        if (src.slice(pos).trim()) return null;
        break;
      }
      pos = TOKEN.lastIndex;
      if (m[1] !== undefined) {
        implicit(); out += m[1]; prev = 'value';
      } else if (m[2] !== undefined) {
        // own-property check: `in` would admit prototype names like "constructor"
        if (!Object.prototype.hasOwnProperty.call(MATH_NAMES, m[2])) return null;
        implicit();
        out += MATH_NAMES[m[2]];
        prev = /^(x|pi|e)$/.test(m[2]) ? 'value' : 'func';
      } else {
        const op = m[3] === '^' ? '**' : m[3];
        if (op === '(') {
          if (prev === 'value') out += '*';
          depth++; out += op; prev = 'op';
        } else if (op === ')') {
          if (--depth < 0) return null;
          out += op; prev = 'value';
        } else if (op === '-' && prev !== 'value') {
          // unary minus: JS rejects "-x**2", so negate by multiplication
          // (** still binds tighter → -(x²), as in math). After ** itself,
          // "2**-x" is valid JS and keeps the right precedence.
          out += prev === 'pow' ? '-' : '(-1)*';
          prev = 'op';
        } else {
          out += op; prev = op === '**' ? 'pow' : 'op';
        }
      }
    }
    return depth === 0 ? out : null;
  }

  function makeFn(expr) {
    const mathy = compileExpr(expr);
    if (mathy == null) return null;
    try {
      const f = new Function('x', `return (${mathy});`);
      f(1); // validate
      return f;
    } catch (e) {
      return null;
    }
  }

  function drawPlot(op) {
    const f = makeFn(op.fn);
    if (!f) return;
    const { x, y, w, h } = op;
    const xmin = op.xmin ?? -10, xmax = op.xmax ?? 10;

    // frame + axes
    const g = el('g', {});
    g.appendChild(el('rect', {
      x, y, width: w, height: h,
      fill: 'rgba(255,255,255,0.02)', stroke: '#333', 'stroke-width': 0.2,
    }));

    // sample the function
    const pts = [];
    let ymin = Infinity, ymax = -Infinity;
    for (let i = 0; i <= 120; i++) {
      const xv = xmin + (xmax - xmin) * (i / 120);
      let yv;
      try { yv = f(xv); } catch (e) { continue; }
      if (!isFinite(yv) || Math.abs(yv) > 1e6) continue;
      pts.push([xv, yv]);
      ymin = Math.min(ymin, yv); ymax = Math.max(ymax, yv);
    }
    if (!pts.length) return;
    if (ymax - ymin < 1e-9) { ymax += 1; ymin -= 1; }
    const pad = (ymax - ymin) * 0.1;
    ymin -= pad; ymax += pad;

    const sx = (xv) => x + ((xv - xmin) / (xmax - xmin)) * w;
    const sy = (yv) => y + h - ((yv - ymin) / (ymax - ymin)) * h;

    // axes through zero when in range
    if (xmin < 0 && xmax > 0) {
      g.appendChild(el('line', { x1: sx(0), y1: y, x2: sx(0), y2: y + h, stroke: '#3a3d4a', 'stroke-width': 0.25 }));
    }
    if (ymin < 0 && ymax > 0) {
      g.appendChild(el('line', { x1: x, y1: sy(0), x2: x + w, y2: sy(0), stroke: '#3a3d4a', 'stroke-width': 0.25 }));
    }

    // the curve — her chalk stroke
    const d = pts.map(([xv, yv], i) => `${i ? 'L' : 'M'}${sx(xv).toFixed(2)},${sy(yv).toFixed(2)}`).join(' ');
    g.appendChild(el('path', { d, fill: 'none', stroke: '#b48ead', 'stroke-width': 0.5, 'stroke-linecap': 'round' }));
    svg.appendChild(g);

    if (op.label) {
      addHtml('div', { left: x + 1, top: y + 1 }, `wb-plot-label`, op.label + '  ·  x ∈ [' + xmin + ', ' + xmax + ']');
    }
  }

  function addHtml(tag, pos, cls, content, tex) {
    const d = document.createElement(tag);
    d.className = cls;
    d.style.left = pos.left + '%';
    d.style.top = pos.top + '%';
    if (tex != null && typeof katex !== 'undefined') {
      try { katex.render(tex, d, { throwOnError: false }); }
      catch (e) { d.textContent = tex; }
    } else {
      d.textContent = content;
    }
    htmlLayer.appendChild(d);
  }

  function drawOp(op) {
    if (!op || typeof op !== 'object') return;
    switch (op.op) {
      case 'clear':
        clear();
        break;
      case 'text': {
        const cls = 'wb-text' + (op.size === 'large' ? ' large' : '');
        addHtml('div', { left: op.x ?? 5, top: op.y ?? 5 }, cls, op.text ?? '');
        break;
      }
      case 'latex':
        addHtml('div', { left: op.x ?? 5, top: op.y ?? 10 }, 'wb-latex', null, op.tex ?? '');
        break;
      case 'line': {
        const attrs = {
          x1: op.x1 ?? 0, y1: op.y1 ?? 0, x2: op.x2 ?? 0, y2: op.y2 ?? 0,
          stroke: '#8a8fa3', 'stroke-width': 0.4, 'stroke-linecap': 'round',
        };
        if (op.arrow) attrs['marker-end'] = 'url(#wb-arrowhead)';
        ensureArrowMarker();
        svg.appendChild(el('line', attrs));
        break;
      }
      case 'circle':
        svg.appendChild(el('circle', {
          cx: op.cx ?? 50, cy: op.cy ?? 50, r: op.r ?? 5,
          fill: 'none', stroke: '#8a8fa3', 'stroke-width': 0.4,
        }));
        break;
      case 'plot':
        drawPlot(op);
        break;
    }
  }

  function ensureArrowMarker() {
    if (svg.querySelector('#wb-arrowhead')) return;
    const defs = el('defs', {});
    const marker = el('marker', {
      id: 'wb-arrowhead', markerWidth: 6, markerHeight: 6,
      refX: 5, refY: 3, orient: 'auto',
    });
    marker.appendChild(el('path', { d: 'M0,0 L6,3 L0,6 z', fill: '#8a8fa3' }));
    defs.appendChild(marker);
    svg.appendChild(defs);
  }

  // entry point — a full op list from one broadcast
  function render(ops) {
    if (!panel || !Array.isArray(ops) || !ops.length) return;
    show(true); // she has something to show — the board opens itself
    ops.forEach((op, i) => {
      if (op.op === 'clear') { drawOp(op); return; }
      setTimeout(() => drawOp(op), 250 + i * 450); // watching her write
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  return { render, clear, show };
})();
