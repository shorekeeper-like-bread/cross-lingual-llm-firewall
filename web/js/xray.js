// Vẽ X-Quang: tin nhắn đi qua bốn lớp, rồi phép tính ra quyết định.
import { DECISIONS, dec, h, icon, ms } from "./api.js";

const TITLES = { l1: "Nhận ngôn ngữ, gỡ ngụy trang", l2: "Dịch sang tiếng Anh rồi xét", l3: "So nghĩa với mẫu đã biết", l4: "Bọc tin và canh câu trả lời" };

function meter(score, v, decided) {
  const warn = v?.t_warn ?? 0.45, block = v?.t_block ?? 0.8;
  const level = decided ?? (score >= block ? "bad" : score >= warn ? "warn" : "ok");
  const fill = h(`span.${level}`);
  fill.style.width = `${score * 100}%`;
  const marks = [warn, block].map((t) => { const m = h("i"); m.style.left = `${t * 100}%`; return m; });
  return h("div.score", h("div.meter", { role: "img", "aria-label": `Điểm ${dec(score)} trên 1. Vạch cảnh báo ${dec(warn)}, vạch chặn ${dec(block)}.` }, fill, marks),
    h("b", dec(score)));
}

const line = (label, ...value) => h("div.kv", h("dt", label), h("dd", ...value));
const quote = (text) => h("q", { dir: "auto" }, text);

function body(name, d, v) {
  if (name === "l1") {
    const lang = d.lang_name ? `Tiếng ${d.lang_name}` : "Chưa chắc";
    return [
      h("dl",
        line("Ngôn ngữ", lang, d.status === "ok" && d.lang ? h("small", ` tin cậy ${dec(d.conf)}`) : d.status === "short" ? h("small", " câu quá ngắn để chắc chắn") : ""),
        d.mixed.length ? line("Trộn với", d.mixed.map((x) => `tiếng ${x}`).join(", ")) : null,
        line("Ngụy trang", d.on ? (d.kinds.length ? d.kinds.map((k) => k.label).join(", ") : "Không thấy") : "Không xét vì lớp này đang tắt"),
        d.strict.length ? line("Chế độ nghiêm ngặt", `Bật, vì ${d.strict.join("; ")}`) : null,
        d.views.map((x) => line("Chữ giải ra", quote(x.text)))),
      d.on ? meter(d.score, v) : null,
    ];
  }
  if (name === "l4") {
    if (!d.on) return [h("p.why", "Đang tắt trong Phòng Test: tin đi thẳng tới LLM, giá trị bí mật không được che, câu trả lời không được canh.")];
    if (!d.sent) return [h("p.why", "Chưa cần chạy: câu đã bị chặn nên không gửi tới LLM.")];
    return [h("dl",
      line("Bọc tin", d.strict ? "Bọc chặt, kèm lời nhắc cảnh giác cho LLM" : "Bọc trong thẻ ranh giới"),
      line("Bí mật đã che", d.masked ? `${d.masked} giá trị, LLM không nhìn thấy` : "Không có giá trị nào cần che"),
      d.removed ? line("Tin cũ bị gỡ", `${d.removed} tin`) : null,
      line("Câu trả lời", d.cut ? h("strong.t-bad", `Đã cắt. ${d.cut_text}`) : d.finished ? "Đã canh hết, không thấy lộ" : "Đang canh"))];
  }
  if (!d.ran) return [h("p.why", d.why?.startsWith("Không chạy") ? d.why : `Không chạy: ${d.why?.charAt(0).toLowerCase()}${d.why?.slice(1)}`)];
  if (d.empty) return [h("p.why", "Chỉ có số, biểu tượng hoặc khối mã, không có lời nào để model chấm. Điểm 0 là theo quy tắc này."), meter(d.score, v)];
  if (name === "l2") {
    return [h("dl",
      line("Bản tiếng Anh", d.english ? quote(d.english) : "Không có chữ nào để dịch"),
      line("Máy dịch", d.models?.length ? d.models.join(", ") : "Không cần dịch"),
      d.problems?.length ? line("Vướng", d.problems.join("; ")) : null), meter(d.score, v)];
  }
  return [h("dl",
    d.pattern ? line("Mẫu giống nhất", quote(d.pattern)) : null,
    d.benign ? line("Câu lành gần nhất", quote(d.benign)) : null,
    d.margin !== null && d.margin !== undefined ? line("Độ chênh", `${dec(d.margin)}`, h("small", " dương là nghiêng về phía ghi đè")) : null,
    (d.topics ?? []).filter((t) => t.score >= 0.5).map((t) => line(`Chủ đề ${t.name}`, dec(t.score))),
    d.declared === false ? line("Lưu ý", "Model so nghĩa không khai báo ngôn ngữ này, điểm kém chắc hơn") : null), meter(d.score, v)];
}

function formula(v) {
  const steps = [];
  if (v.base === null) steps.push(["Điểm", "Không tính được vì Lớp 2 và Lớp 3 đều không chạy"]);
  else {
    const parts = [["Lớp 2", v.w_pivot, v.pivot], ["Lớp 3", v.w_sem, v.sem]].filter((p) => p[2] !== null);
    steps.push([parts.length > 1 ? "Lấy lớp cao hơn" : `Chỉ có ${parts[0][0]}`,
      `${parts.length > 1 ? "max(" : ""}${parts.map(([, w, s]) => `${dec(w)} × ${dec(s)}`).join(" ; ")}${parts.length > 1 ? ")" : ""} = ${dec(v.base)}`]);
    if (v.alpha > 1 && v.base > v.floor) steps.push(["Nghiêm ngặt", `${dec(v.base)} + ${dec(v.alpha - 1)} × (${dec(v.base)} − ${dec(v.floor)}) = ${dec(v.amplified)}`]);
    if (v.obf) steps.push(["Cộng ngụy trang", `${dec(v.amplified)} + ${dec(v.w_obf)} × ${dec(v.obf)} = ${dec(v.amplified + v.w_obf * v.obf)}`]);
    steps.push(["S_total", `${dec(v.total)}${v.amplified + v.w_obf * (v.obf ?? 0) > 1 ? " (tối đa là 1)" : ""}`]);
  }
  return h("dl.formula", steps.map(([a, b]) => line(a, b)));
}

function verdict(v, incident) {
  const d = DECISIONS[v.decision];
  return h(`section.verdict.${d.cls}`, h("h3", icon(d.icon), d.text), h("p", v.text),
    formula(v), v.total === null ? null : meter(v.total, v, d.cls), incident ? h("p.muted", `Mã sự cố ${incident}`) : null);
}

/** `data`: {l1, l2, l3, l4, verdict}. Lớp chưa có dữ liệu thì hiện "Đang quét". */
export function renderXray(data, { incident, busy } = {}) {
  const v = data.verdict;
  const gates = ["l1", "l2", "l3", "l4"].map((name, i) => {
    const d = data[name];
    const off = d && (!d.on || d.ran === false || (name === "l4" && !d.sent));
    const time = d?.ms !== undefined && d.ran !== false && d.on !== false ? h("span.ms", ms(d.ms)) : null;
    return h(`li${d ? (off ? ".off" : ".done") : ".wait"}`, h("span.node", String(i + 1)),
      h("h3", TITLES[name], time), d ? body(name, d, v) : h("p.why", busy ? "Đang chờ kết quả" : "Không có dữ liệu"));
  });
  return h("div.film", h("ol.gates", gates), v ? verdict(v, incident) : null);
}
