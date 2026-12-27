// Màn 2: Bảng điều khiển.
import { api, bus, h, int, ms, pct, toast } from "./api.js";
import { bars, stackedColumns } from "./charts.js";

const RANGES = [["24h", "24 giờ"], ["7d", "7 ngày"], ["30d", "30 ngày"]];
const GROUPS = [["en", "Tiếng Anh"], ["vi", "Tiếng Việt"], ["common", "Phổ biến khác"], ["low", "Ngôn ngữ hiếm"], ["unknown", "Chưa rõ"]];
let range = "24h";

const tile = (label, value, ...note) => h("div.tile", h("h2", label), h("p.big", value), ...note);

function view(d) {
  if (!d.total) return h("div.empty", h("h2", "Chưa có lượt nào trong khoảng này"), h("p", "Gửi thử vài câu ở Phòng Test."), h("a.button", { href: "#test" }, "Mở Phòng Test"));
  const blocked = d.groups.reduce((n, g) => n + g.blocked, 0);
  const groups = new Map(d.groups.map((g) => [g.lang_group, g]));
  return h("div",
    h("div.tiles",
      tile("Tổng số lượt", int(d.total), h("p.muted", `${int(d.cut)} câu trả lời bị cắt vì sắp lộ bí mật`)),
      tile("Số lượt bị chặn", int(blocked), h("p.muted", `${pct(blocked / d.total)} tổng số lượt`)),
      h("div.tile", h("h2", "Tỷ lệ chặn theo nhóm"), h("dl.groups", GROUPS.filter(([k]) => groups.has(k)).map(([k, name]) => {
        const g = groups.get(k);
        return h("div.kv", h("dt", name), h("dd", h("b", pct(g.blocked / g.total)), h("small", ` ${int(g.blocked)}/${int(g.total)}`)));
      }))),
      tile("Độ trễ thêm", ms(d.avg_ms), h("p.muted", `Trung bình. 95% số lượt dưới ${ms(d.p95_ms)}`))),
    h("div.charts",
      h("section.card", h("h2", "Số lượt theo ngôn ngữ"), stackedColumns(d.langs)),
      h("section.card", h("h2", "Nguyên nhân bị chặn"), d.reasons.length ? bars(d.reasons) : h("p.muted", "Chưa có lượt nào bị chặn."))));
}

export function mount(main) {
  const box = h("div");
  let timer, seen = 0;
  const load = async () => {
    const mine = ++seen;
    try {
      const d = await api("GET", `/api/stats?range=${range}`);
      if (mine === seen) box.replaceChildren(view(d));
    } catch (e) { toast(e.message, true); }
  };
  main.replaceChildren(h("div.screen", h("div.row.between", h("h1", "Bảng điều khiển"),
    h("fieldset.seg", h("legend.sr", "Khoảng thời gian"), RANGES.map(([k, t]) => h("label", h("input", { type: "radio", name: "range", checked: k === range, onchange: () => { range = k; load(); } }), h("span", t))))), box));
  const later = () => { clearTimeout(timer); timer = setTimeout(load, 800); };
  bus.addEventListener("log_added", later);
  load();
  return () => { clearTimeout(timer); seen += 1; bus.removeEventListener("log_added", later); };
}
