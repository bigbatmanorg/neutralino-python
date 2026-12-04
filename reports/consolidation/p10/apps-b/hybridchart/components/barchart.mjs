// A custom SVG bar chart written by hand (plain JavaScript, no build step).
// Python: ui.CustomComponent("bar-chart", props={"title", "series": [{"label", "value"}], "selected"}).
// Events to Python: "rendered" {count, total, selected, rect, bars}, "select" {index, label, value}.
// Commands from Python: "selection" -> {index, label, value} | null.
const SVG = 'http://www.w3.org/2000/svg';

window.NeutralinoUI.registerComponent('bar-chart', () => {
  let root, svg, caption, emitFn;
  let series = [];
  let selected = null;

  function geometry() {
    const r = svg.getBoundingClientRect();
    const w = r.width / Math.max(series.length, 1);
    return {
      rect: { left: r.left, top: r.top, width: r.width, height: r.height },
      bars: series.map((_, i) => ({ cx: r.left + (i + 0.5) * w, bottom: r.top + r.height - 6 })),
    };
  }

  function render(props) {
    series = Array.isArray(props.series) ? props.series : [];
    selected = Number.isInteger(props.selected) ? props.selected : null;
    caption.textContent = props.title ?? 'Chart';
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    const W = svg.clientWidth || 600, H = svg.clientHeight || 300, pad = 4;
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    const max = Math.max(1, ...series.map((d) => d.value));
    const bw = W / Math.max(series.length, 1);
    series.forEach((d, i) => {
      // minimum height 14 so the bottom strip of every bar is clickable
      const h = Math.max(14, (d.value / max) * (H - 30));
      const g = document.createElementNS(SVG, 'g');
      const rect = document.createElementNS(SVG, 'rect');
      rect.setAttribute('x', String(i * bw + pad));
      rect.setAttribute('y', String(H - h));
      rect.setAttribute('width', String(bw - 2 * pad));
      rect.setAttribute('height', String(h));
      rect.setAttribute('class', i === selected ? 'bar bar-selected' : 'bar');
      rect.dataset.index = String(i);
      const text = document.createElementNS(SVG, 'text');
      text.setAttribute('x', String(i * bw + bw / 2));
      text.setAttribute('y', String(H - h - 6));
      text.setAttribute('text-anchor', 'middle');
      text.setAttribute('class', 'bar-label');
      text.textContent = `${d.label} ${d.value}`;
      g.append(rect, text);
      svg.append(g);
    });
    // report after layout so the rectangle is real
    requestAnimationFrame(() => emitFn('rendered', {
      count: series.length,
      total: series.reduce((s, d) => s + d.value, 0),
      selected,
      ...geometry(),
    }));
  }

  function onClick(ev) {
    const t = ev.target;
    if (!(t instanceof SVGRectElement) || t.dataset.index === undefined) return;
    const i = Number(t.dataset.index);
    emitFn('select', { index: i, label: series[i].label, value: series[i].value });
  }

  return {
    mount(el, props, emit) {
      root = el;
      emitFn = emit;
      root.classList.add('bar-chart');
      caption = document.createElement('div');
      caption.className = 'bar-chart-caption';
      svg = document.createElementNS(SVG, 'svg');
      svg.setAttribute('class', 'bar-chart-svg');
      svg.addEventListener('click', onClick);
      root.append(caption, svg);
      render(props);
    },
    update(props) { render(props); },
    command(name) {
      if (name === 'selection') {
        return selected === null ? null : { index: selected, ...series[selected] };
      }
      throw new Error(`unknown command ${name}`);
    },
    dispose() { svg.removeEventListener('click', onClick); },
  };
});
