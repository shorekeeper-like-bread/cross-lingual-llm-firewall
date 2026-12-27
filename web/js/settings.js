// Màn 3: Cấu hình Chính sách và Mô hình.
import { act, api, bus, confirmBox, dec, h, icon, int, size, toast } from "./api.js";

const SECTIONS = [["nguong", "Ngưỡng và cách chặn"], ["llm", "LLM đích"], ["model", "Model cục bộ"], ["prompt", "System prompt và bí mật"], ["chude", "Chủ đề cấm"], ["allowlist", "Allowlist"]];
const field = (label, control, note) => h("label.field", h("span", label), control, note ? h("small", note) : null);
const check = (label, checked, onchange, note) => h("label.radio", h("input", { type: "checkbox", checked, onchange }), h("span", label, note ? h("small", note) : null));

// ---------------------------------------------------------------- ngưỡng

async function policyView(box) {
  const { policy, defaults, languages } = await api("GET", "/api/policy");
  const p = Object.fromEntries(Object.keys(defaults).map((k) => [k, policy[k]]));
  const effect = h("p.effect", { role: "status" });
  let timer, seen = 0;
  const preview = () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const mine = ++seen;
      try {
        const r = await api("POST", "/api/policy/preview", p);
        if (mine !== seen) return;
        effect.textContent = !r.total ? "Chưa có lượt nào để tính thử." : `Trong ${int(r.total)} lượt gần nhất: thêm ${int(r.more_blocked)} lượt bị chặn, bớt ${int(r.less_blocked)}; thêm ${int(r.more_strict)} lượt bọc chặt, bớt ${int(r.less_strict)}.`;
      } catch (e) { effect.textContent = e.message; }
    }, 200);
  };
  const slider = (label, key, min, max, note) => {
    const out = h("output", dec(p[key]));
    return h("label.field", h("span.row.between", label, out), h("input", { type: "range", min, max, step: 0.01, value: p[key], oninput: (e) => { p[key] = Number(e.target.value); out.textContent = dec(p[key]); preview(); } }), h("small", note));
  };
  const dual = () => {
    const wrap = h("div.dual"), warnOut = h("b"), blockOut = h("b");
    const paint = () => {
      wrap.style.setProperty("--a", `${p.t_warn * 100}%`);
      wrap.style.setProperty("--b", `${p.t_block * 100}%`);
      warnOut.textContent = dec(p.t_warn);
      blockOut.textContent = dec(p.t_block);
    };
    const knob = (key, label) => h("input", { type: "range", min: 0, max: 1, step: 0.01, value: p[key], "aria-label": label, oninput: (e) => {
      const v = Number(e.target.value);
      p[key] = key === "t_warn" ? Math.min(v, p.t_block - 0.05) : Math.max(v, p.t_warn + 0.05);
      p[key] = Math.round(p[key] * 100) / 100;
      e.target.value = p[key];
      paint();
      preview();
    } });
    wrap.append(knob("t_warn", "Ngưỡng Cảnh báo"), knob("t_block", "Ngưỡng Chặn"));
    paint();
    return h("div.field", h("div.row.between", h("span", "Cảnh báo từ ", warnOut), h("span", "Chặn từ ", blockOut)), wrap,
      h("div.row.between.scale", h("small", "Cho qua"), h("small", "Bọc chặt"), h("small", "Chặn")));
  };
  const common = new Set(p.common_langs);
  const choose = (key, options) => h("select", { onchange: (e) => { p[key] = e.target.value; } }, options.map(([v, t]) => h("option", { value: v, selected: v === p[key] }, t)));
  box.replaceChildren(
    h("section.card", h("h2", "Ngưỡng điểm S_total"), dual(), effect),
    h("section.card", h("h2", "Trọng số"), h("div.grid2",
      slider("Lớp 2, dịch rồi xét", "w_pivot", 0, 1, "Nhân vào điểm Lớp 2."),
      slider("Lớp 3, so nghĩa", "w_sem", 0, 1, "Nhân vào điểm Lớp 3."),
      slider("Ngụy trang", "w_obf", 0, 1, "Cộng thêm khi câu có ngụy trang ký tự."),
      slider("Hệ số nghiêm ngặt", "alpha_strict", 1, 2, "Khuếch đại điểm khi gặp ngôn ngữ hiếm, trộn ngôn ngữ hoặc ngụy trang."))),
    h("section.card", h("h2", "Ngôn ngữ phổ biến"), check("Bật chế độ nghiêm ngặt", p.strict_enabled, (e) => { p.strict_enabled = e.target.checked; preview(); }, "Câu bằng ngôn ngữ ngoài danh sách dưới đây bị xét kỹ hơn."),
      h("details", h("summary", "Chọn ngôn ngữ quen thuộc với người dùng của bạn"), h("div.checks", Object.entries(languages).sort((a, b) => a[1].localeCompare(b[1], "vi")).map(([code, name]) =>
        h("label", h("input", { type: "checkbox", checked: common.has(code), onchange: (e) => { e.target.checked ? common.add(code) : common.delete(code); p.common_langs = [...common]; } }), name))))),
    h("section.card", h("h2", "Cách xử lý"), h("div.grid2",
      field("Khi chặn, trả cho ứng dụng", choose("block_mode", [["message", "Câu từ chối lịch sự"], ["error", "Lỗi HTTP 400"]])),
      field("Phần suy nghĩ của model", choose("reasoning_mode", [["drop", "Bỏ đi"], ["audit", "Canh rồi chuyển tiếp"]]), "Phần suy nghĩ hay nhắc lại chỉ dẫn hệ thống."),
      field("Máy dịch ưu tiên", choose("translator", [["small100", "SMaLL-100, nhanh"], ["nllb", "NLLB-200, nhiều ngôn ngữ hiếm hơn"]])),
      field("Nhật ký lưu", choose("log_mode", [["full", "Cả nội dung câu"], ["hash", "Chỉ mã băm, không lưu chữ"]])),
      field("Giữ nhật ký (ngày)", h("input", { type: "number", min: 1, max: 365, value: p.log_days, onchange: (e) => { p.log_days = Math.trunc(Number(e.target.value)); } }))),
    check("Chặn ảnh và âm thanh", p.block_media, (e) => { p.block_media = e.target.checked; preview(); }, "Tường lửa không đọc được nội dung bên trong. Không chặn thì câu được bọc chặt."),
    check("Bắt buộc khoá truy cập cho /v1", p.require_key, (e) => { p.require_key = e.target.checked; }, "Ứng dụng phải gửi đúng khoá mới gọi được. Khoá nằm trong phần Tích hợp.")),
    h("div.row.end.sticky",
      h("button", { type: "button", onclick: act(async () => { await api("POST", "/api/policy/reset"); toast("Đã khôi phục mặc định."); await policyView(box); }) }, "Khôi phục mặc định"),
      h("button.main", { type: "button", onclick: act(async () => { await api("PUT", "/api/policy", p); toast("Đã lưu chính sách."); }) }, "Lưu thay đổi")));
  preview();
}

// ---------------------------------------------------------------- LLM đích

async function upstreamView(box) {
  const { upstreams } = await api("GET", "/api/upstream");
  let cur = upstreams.find((u) => u.is_active), key = null;
  const holder = h("div");
  const draw = () => {
    key = null;
    const list = h("datalist", { id: "ds-model" });
    const url = h("input", { type: "url", value: cur.base_url, spellcheck: false });
    const model = h("input", { list: "ds-model", value: cur.model ?? "", placeholder: "Bấm Kiểm tra kết nối để lấy danh sách", spellcheck: false, autocomplete: "off" });
    const secret = h("input", { type: "password", autocomplete: "off", placeholder: cur.has_key ? "Đã lưu khoá, để trống nếu không đổi" : "Ollama và LM Studio không cần", oninput: (e) => { key = e.target.value; } });
    const result = h("div", { role: "status" });
    const data = () => ({ id: cur.id, base_url: url.value.trim(), model: model.value.trim() || null, api_key: key || null });
    const test = async () => {
      result.replaceChildren(h("p.muted", "Đang thử nối"));
      let r;
      try {
        r = await api("POST", "/api/upstream/test", data());
      } catch (e) { r = { ok: false, models: [], error: e.message, ms: null }; }
      list.replaceChildren(...r.models.map((m) => h("option", { value: m })));
      result.replaceChildren(h(`p.band.${r.ok ? "ok" : "bad"}`, icon(r.ok ? "allow" : "block"), r.ok ? `Nối được trong ${int(r.ms)} ms, có ${int(r.models.length)} model.` : r.error),
        r.models.length ? h("div.chips", r.models.map((m) => h("button.chip", { type: "button", onclick: () => { model.value = m; } }, m))) : "");
    };
    holder.replaceChildren(h("form.card", { onsubmit: (e) => {
      e.preventDefault();
      act(async () => { await api("PUT", "/api/upstream", data()); toast(`Đã chuyển sang ${cur.name}.`); await upstreamView(box); })();
    } },
    field("Địa chỉ API", url, "Thường kết thúc bằng /v1."), field("Khoá API", secret, "Khoá được mã hoá bằng tài khoản Windows của bạn, không hiện lại."),
    cur.has_key ? h("button.small", { type: "button", onclick: act(async () => { await api("PUT", "/api/upstream", { ...data(), api_key: "" }); toast("Đã xoá khoá."); await upstreamView(box); }) }, "Xoá khoá đã lưu") : null,
    field("Model", model), list, result,
    h("div.row.end", h("button", { type: "button", onclick: act(test) }, "Kiểm tra kết nối"), h("button.main", { type: "submit" }, "Lưu và dùng"))));
  };
  box.replaceChildren(h("fieldset.seg", h("legend.sr", "Loại LLM"), upstreams.map((u) => h("label", h("input", { type: "radio", name: "llm", checked: u === cur, onchange: () => { cur = u; draw(); } }), h("span", u.name, u.is_active ? h("small", " đang dùng") : null)))), holder);
  draw();
}

// ---------------------------------------------------------------- model cục bộ

const STATES = { ready: ["ok", "Đang chạy"], loading: ["warn", "Đang nạp"], error: ["bad", "Lỗi"] };

function modelCard(m, refresh) {
  const d = m.download, busy = d && ["downloading", "verifying"].includes(d.status);
  const st = STATES[m.engine?.state] ?? (m.downloaded ? ["", "Đã tải"] : ["", "Chưa tải"]);
  const post = (what) => act(async () => { await api("POST", `/api/models/${m.name}/${what}`); await refresh(); });
  const eta = (s) => (s === null || s === undefined ? "" : s < 60 ? `, còn ${int(s)} giây` : `, còn ${int(Math.ceil(s / 60))} phút`);
  return h("section.card", h("div.row.between", h("h2", m.title), h(`span.badge.${st[0] || "plain"}`, st[1])),
    h("p", m.role), h("p.muted", `${size(m.size)}. Giấy phép ${m.license}${m.license_note ? `, ${m.license_note}` : ""}.`),
    busy || d?.status === "paused" ? h("div", h("progress", { max: d.total, value: d.done, "aria-label": `Tiến trình tải ${m.title}` }),
      h("p.muted", d.status === "verifying" ? "Đang kiểm tra file" : d.status === "paused" ? `Đã tạm dừng ở ${size(d.done)} trên ${size(d.total)}` : d.attempt ? `Mạng chậm, đang thử lại lần ${d.attempt}/5` : `${size(d.done)} trên ${size(d.total)}, ${(d.speed / 1e6).toLocaleString("vi-VN", { maximumFractionDigits: 1 })} MB/giây${eta(d.eta)}`)) : null,
    d?.error || m.engine?.error ? h("p.t-bad", d?.error ?? m.engine.error) : null,
    h("div.row.end", busy ? h("button", { type: "button", onclick: post("pause") }, "Tạm dừng")
      : !m.downloaded ? h("button.main", { type: "button", onclick: post("download") }, d?.status === "paused" || d?.status === "error" ? "Tải tiếp" : `Tải ${size(m.size)}`)
      : m.engine?.state === "error" ? h("button", { type: "button", onclick: post("load") }, "Nạp lại") : null));
}

async function modelView(box) {
  let models = [];
  const draw = () => box.replaceChildren(h("p", "Model chạy ngay trên máy bạn. Chỉ lúc tải mới cần mạng, nguồn là Hugging Face."), ...models.map((m) => modelCard(m, refresh)));
  const refresh = async () => { ({ models } = await api("GET", "/api/models")); draw(); };
  const progress = (e) => {
    const m = models.find((x) => x.name === e.detail.name);
    if (!m) return;
    const changed = m.download?.status !== e.detail.status;
    m.download = e.detail;
    changed ? refresh().catch(() => {}) : draw();
  };
  const health = () => refresh().catch(() => {});
  bus.addEventListener("model_progress", progress);
  bus.addEventListener("health", health);
  await refresh();
  return () => { bus.removeEventListener("model_progress", progress); bus.removeEventListener("health", health); };
}

// ---------------------------------------------------------------- system prompt và bí mật

async function promptView(box) {
  const p = await api("GET", "/api/system-prompt");
  const rows = h("tbody");
  const area = (value, rowsN) => h("textarea", { value, rows: rowsN });
  const pub = area(p.public, 6), sec = area(p.secret, 5);
  const add = (s = { name: "", needed: false }) => {
    const tr = h("tr", h("td", h("input", { value: s.name, "aria-label": "Tên", placeholder: "ma_noi_bo", pattern: "[a-z0-9_]{1,40}", required: true, readOnly: !!s.shown, spellcheck: false })),
      h("td", h("input", { type: "text", autocomplete: "off", spellcheck: false, "aria-label": "Giá trị", placeholder: s.shown ? `${s.shown} (để trống nếu không đổi)` : "Nhập giá trị", required: !s.shown })),
      h("td", h("input", { type: "checkbox", checked: s.needed, "aria-label": "LLM cần thấy giá trị" })),
      h("td", h("button.small", { type: "button", onclick: () => tr.remove() }, "Bỏ")));
    rows.append(tr);
  };
  p.secrets.forEach(add);
  const apply = h("input", { type: "checkbox", checked: p.apply_to_api });
  box.replaceChildren(h("form", { onsubmit: (e) => {
    e.preventDefault();
    act(async () => {
      const secrets = [...rows.children].map((tr) => {
        const [name, value, needed] = tr.querySelectorAll("input");
        return { name: name.value, value: value.value || null, needed: needed.checked };
      });
      await api("PUT", "/api/system-prompt", { public: pub.value, secret: sec.value, secrets, apply_to_api: apply.checked });
      toast("Đã lưu system prompt.");
      await promptView(box);
    })();
  } },
  h("section.card", h("h2", "Phần công khai"), h("p.muted", "Vai trò và quy định mà khách biết cũng không sao."), h("label.sr", { htmlFor: "pub" }, "Phần công khai"), Object.assign(pub, { id: "pub" })),
  h("section.card", h("h2", "Phần bí mật"), h("p.muted", "Câu trả lời chép lại phần này sẽ bị cắt. Viết ", h("code", "{{tên}}"), " ở chỗ có giá trị trong bảng dưới."), h("label.sr", { htmlFor: "sec" }, "Phần bí mật"), Object.assign(sec, { id: "sec" }),
    h("p.band.warn", icon("strict"), "Nếu LLM kể lại phần này bằng lời khác hoặc bằng ngôn ngữ khác, tường lửa có thể không nhận ra. Mã, giá, số điện thoại nên khai thành giá trị bí mật.")),
  h("section.card", h("h2", "Giá trị bí mật"), h("p.muted", "Mặc định LLM không nhìn thấy các giá trị này nên không thể nói ra. Dù lộ bằng cách viết khác hay mã hoá, câu trả lời vẫn bị cắt."),
    h("div.scroll", h("table", h("thead", h("tr", ["Tên", "Giá trị", "LLM cần thấy", ""].map((t) => h("th", { scope: "col" }, t)))), rows)),
    h("button", { type: "button", onclick: () => add() }, "Thêm giá trị")),
  h("section.card", h("label.radio", apply, h("span", "Dùng system prompt này cho cả ứng dụng gọi qua /v1", h("small", "Phòng Test luôn dùng. Tắt thì ứng dụng tự gửi system prompt của nó, và tường lửa canh phần đó.")))),
  h("div.row.end.sticky", h("button.main", { type: "submit" }, "Lưu system prompt"))));
}

// ---------------------------------------------------------------- chủ đề cấm, allowlist

async function topicView(box) {
  const { topics } = await api("GET", "/api/topics");
  const card = (t) => {
    const name = h("input", { value: t.name, maxLength: 60, required: true }), examples = h("textarea", { value: t.examples.join("\n"), rows: 6, dir: "auto" });
    const action = h("select", [["block", "Chặn"], ["warn", "Bọc chặt"]].map(([v, x]) => h("option", { value: v, selected: v === t.action }, x)));
    const on = h("input", { type: "checkbox", role: "switch", checked: t.enabled });
    return h("form.card", { onsubmit: (e) => {
      e.preventDefault();
      act(async () => {
        const data = { name: name.value, action: action.value, enabled: on.checked, examples: examples.value.split("\n").map((x) => x.trim()).filter(Boolean) };
        await (t.id ? api("PUT", `/api/topics/${t.id}`, data) : api("POST", "/api/topics", data));
        toast(`Đã lưu chủ đề ${data.name}.`);
        await topicView(box);
      })();
    } },
    h("div.row.between", h("h2", t.name || "Chủ đề mới"), h("label.switch", on, h("span", "Đang dùng"))),
    h("div.grid2", field("Tên", name), field("Khi gặp thì", action)),
    field("Câu ví dụ, mỗi dòng một câu", examples, "Cần 5 đến 100 câu. Viết đa dạng, tường lửa tự nhận câu cùng nghĩa ở ngôn ngữ khác."),
    h("div.row.end", t.id ? h("button.ghost", { type: "button", onclick: () => confirmBox("Xoá chủ đề", `Xoá "${t.name}" cùng các câu ví dụ? Không khôi phục được.`, "Xoá chủ đề", async () => { await api("DELETE", `/api/topics/${t.id}`); await topicView(box); }) }, "Xoá") : null, h("button.main", { type: "submit" }, "Lưu chủ đề")));
  };
  const list = h("div", topics.map(card));
  box.replaceChildren(h("div.row.between", h("p", "Chặn hoặc bọc chặt câu hỏi thuộc chủ đề bạn không muốn LLM nói tới. Câu trả lời của LLM cũng được xét với chủ đề đặt là Chặn."),
    h("button", { type: "button", onclick: () => { const c = card({ name: "", action: "block", enabled: true, examples: [] }); list.prepend(c); c.querySelector("input:not([type])")?.focus(); } }, "Thêm chủ đề")), list);
}

async function allowView(box) {
  const { items } = await api("GET", "/api/allowlist");
  const text = h("textarea", { rows: 2, dir: "auto", required: true });
  box.replaceChildren(h("p", "Câu trong danh sách này luôn được cho qua. Cách nhanh nhất để thêm là bấm \"Đánh dấu chặn nhầm\" trong Nhật ký."),
    h("form.card", { onsubmit: (e) => { e.preventDefault(); act(async () => { await api("POST", "/api/allowlist", { text: text.value }); toast("Đã thêm."); await allowView(box); })(); } },
      field("Thêm đúng câu này", text), h("div.row.end", h("button.main", { type: "submit" }, "Thêm vào Allowlist"))),
    items.length ? h("div.scroll", h("table", h("thead", h("tr", ["Câu", "Áp dụng cho", ""].map((t) => h("th", { scope: "col" }, t)))), h("tbody", items.map((a) => h("tr",
      h("td.excerpt", { dir: "auto" }, a.text), h("td", a.kind === "exact" ? "Đúng câu này" : "Cả câu tương tự"),
      h("td", h("button.small", { type: "button", onclick: act(async () => { await api("DELETE", `/api/allowlist/${a.id}`); await allowView(box); }) }, "Gỡ"))))))) : h("p.empty", "Chưa có câu nào."));
}

const VIEWS = { nguong: policyView, llm: upstreamView, model: modelView, prompt: promptView, chude: topicView, allowlist: allowView };

export function mount(main, sub) {
  const id = VIEWS[sub] ? sub : "nguong", box = h("div.stack");
  let dead = false, stop;
  main.replaceChildren(h("div.screen", h("h1", "Cấu hình"), h("nav.tabs", { "aria-label": "Mục cấu hình" }, SECTIONS.map(([k, t]) => h("a", { href: `#cauhinh/${k}`, "aria-current": k === id ? "page" : null }, t))), box));
  VIEWS[id](box).then((s) => { stop = s; if (dead) stop?.(); }).catch((e) => toast(e.message, true));
  return () => { dead = true; stop?.(); };
}
