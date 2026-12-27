// Hai biểu đồ SVG tự vẽ, có bảng số đi kèm cho người dùng trình đọc màn hình.
import { DECISIONS, h, int } from "./api.js";

const NS = "http://www.w3.org/2000/svg";
function s(tag, attrs, ...kids) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  el.append(...kids);
  return el;
}

let tip;
function hover(el, text) {
  el.setAttribute("tabindex", "0");
  el.setAttribute("role", "img");
  el.setAttribute("aria-label", text);
  const show = () => {
    tip ??= document.body.appendChild(h("div.tip"));
    tip.textContent = text;
    tip.hidden = false;
    const r = el.getBoundingClientRect();
    tip.style.left = `${Math.min(innerWidth - tip.offsetWidth - 8, Math.max(8, r.left + r.width / 2 - tip.offsetWidth / 2))}px`;
    tip.style.top = `${Math.max(8, r.top - tip.offsetHeight - 6)}px`;
  };
  const hide = () => { if (tip) tip.hidden = true; };
  el.addEventListener("pointerenter", show);
  el.addEventListener("focus", show);
  el.addEventListener("pointerleave", hide);
  el.addEventListener("blur", hide);
  return el;
}

function niceMax(max) {
  const unit = 10 ** Math.floor(Math.log10(Math.max(max, 1)));
  const top = [1, 2, 4, 5, 10].map((k) => k * unit).find((x) => x >= max);
  return Math.max(top, 4);
}

/** Vẽ lại khi khung đổi bề rộng. */
function responsive(draw) {
  const box = h("div.plot");
  let last = 0;
  new ResizeObserver(([e]) => {
    const w = Math.floor(e.contentRect.width);
    if (w && w !== last) { last = w; box.replaceChildren(draw(w)); }
  }).observe(box);
  return box;
}

const SERIES = [["allow", "ALLOW"], ["strict", "STRICT_PASS"], ["block", "BLOCK"]];

export function stackedColumns(rows) {
  const height = 240, top = 18, base = height - 40, left = 40;
  const max = niceMax(Math.max(...rows.map((r) => r.total)));
  const y = (v) => base - (v / max) * (base - top);
  const plot = responsive((width) => {
    const band = (width - left) / rows.length, bar = Math.min(24, band * 0.6);
    const svg = s("svg", { width, height, role: "group", "aria-label": "Số lượt theo ngôn ngữ" });
    for (let i = 0; i <= 4; i += 1) {
      const v = (max / 4) * i;
      svg.append(s("line", { x1: left, x2: width, y1: y(v), y2: y(v), class: i ? "grid" : "axis" }),
        s("text", { x: left - 8, y: y(v) + 4, "text-anchor": "end" }, int(v)));
    }
    rows.forEach((r, i) => {
      const x = left + band * i + (band - bar) / 2;
      const parts = SERIES.filter(([k]) => r[k]);
      const g = s("g", {});
      let sum = 0;
      parts.forEach(([k, d], j) => {
        const y1 = y(sum), y0 = y(sum + r[k]), last = j === parts.length - 1;
        const hgt = Math.max(1, y1 - y0 - (j ? 2 : 0)), rad = last ? Math.min(4, hgt) : 0, t = y0, b = y0 + hgt;
        g.append(s("path", { class: `f-${DECISIONS[d].cls}`, d: `M${x} ${b}V${t + rad}q0 ${-rad} ${rad} ${-rad}h${bar - 2 * rad}q${rad} 0 ${rad} ${rad}V${b}z` }));
        sum += r[k];
      });
      g.append(s("rect", { x: left + band * i, y: top, width: band, height: base - top, fill: "transparent" }));
      hover(g, `Tiếng ${r.name}: ${SERIES.map(([k, d]) => `${DECISIONS[d].text.toLowerCase()} ${int(r[k])}`).join(", ")}`);
      const words = r.name.split(" "), half = Math.ceil(words.length / 2);
      const lines = r.name.length > 8 && words.length > 1 ? [words.slice(0, half).join(" "), words.slice(half).join(" ")] : [r.name];
      const cx = left + band * i + band / 2;
      svg.append(g, s("text", { x: cx, y: y(r.total) - 6, "text-anchor": "middle", class: "val" }, int(r.total)),
        ...lines.map((t, j) => s("text", { x: cx, y: base + 16 + j * 14, "text-anchor": "middle" }, t)));
    });
    return svg;
  });
  return h("div", h("div.legend", SERIES.map(([, d]) => h("span", h(`i.f-${DECISIONS[d].cls}`), DECISIONS[d].text))), plot,
    table(["Ngôn ngữ", "Cho qua", "Bọc chặt", "Chặn", "Tổng"], rows.map((r) => [r.name, r.allow, r.strict, r.block, r.total])));
}

export function bars(rows) {
  const max = Math.max(...rows.map((r) => r.total));
  const plot = responsive((width) => {
    const step = 46, svg = s("svg", { width, height: rows.length * step, role: "group", "aria-label": "Nguyên nhân bị chặn" });
    rows.forEach((r, i) => {
      const y = i * step + 20, w = Math.max(6, (r.total / max) * (width - 50));
      const g = s("g", {}, s("path", { class: "f-one", d: `M0 ${y}h${w - 4}q4 0 4 4v6q0 4 -4 4H0z` }), s("rect", { x: 0, y: y - 18, width, height: step - 6, fill: "transparent" }));
      hover(g, `${r.text} ${int(r.total)} lượt`);
      const label = s("text", { x: 0, y: y - 6 }, r.text.length * 6.4 > width ? `${r.text.slice(0, Math.floor(width / 6.8))}…` : r.text);
      svg.append(g, label, s("text", { x: w + 8, y: y + 12, class: "val" }, int(r.total)));
    });
    return svg;
  });
  return h("div", plot, table(["Nguyên nhân", "Số lượt"], rows.map((r) => [r.text, r.total])));
}

const table = (head, rows) => h("details.data", h("summary", "Xem bảng số"), h("table",
  h("thead", h("tr", head.map((x) => h("th", { scope: "col" }, x)))),
  h("tbody", rows.map((r) => h("tr", r.map((x) => h("td", typeof x === "number" ? int(x) : x)))))));
