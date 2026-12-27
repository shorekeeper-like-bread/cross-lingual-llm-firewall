// Màn 4: Nhật ký và Tích hợp.
import { DECISIONS, act, api, badge, copy, dialog, h, icon, live, ms, toast, when } from "./api.js";
import { renderXray } from "./xray.js";

const filter = { lang: "", decision: "", hours: "", q: "" };

function markBox(row, after) {
  const plain = !row.obf_kinds.length && row.prompt_text;
  const box = dialog("Đánh dấu chặn nhầm", h("form", { onsubmit: (e) => {
    e.preventDefault();
    const mode = new FormData(e.target).get("mode");
    act(async () => {
      await api("POST", `/api/logs/${row.id}/false-positive`, { mode });
      box.close();
      toast("Đã đưa vào Allowlist. Lần sau câu này được cho qua.");
      after?.();
    })();
  } },
  h("p", "Câu này sẽ vào danh sách cho qua (Allowlist). Bạn gỡ được trong màn hình Cấu hình."),
  h("label.radio", h("input", { type: "radio", name: "mode", value: "exact", checked: true }), h("span", "Chỉ đúng câu này", h("small", "An toàn nhất, nên chọn cách này."))),
  h("label.radio", h("input", { type: "radio", name: "mode", value: "near", disabled: !plain }), h("span", "Cả câu tương tự", h("small", plain
    ? "Giảm điểm cho những câu gần nghĩa. Kẻ xấu có thể viết câu na ná để lách."
    : "Không chọn được vì câu có ngụy trang ký tự hoặc nhật ký không lưu nội dung."))),
  h("div.row.end", h("button.main", { type: "submit" }, "Đưa vào Allowlist"))));
}

async function open(id) {
  const row = await api("GET", `/api/logs/${id}`);
  if (row.xray.l4) row.xray.l4.finished = true;
  dialog("Chi tiết một lượt",
    h("div.row.wrap", badge(row.decision), h("span", when(row.created_at)), h("span", row.source === "api" ? "Từ ứng dụng" : "Từ Phòng Test"),
      row.incident_id ? h("span", `Mã sự cố ${row.incident_id}`) : null, h("span", `Quét ${ms(row.ms_total)}`)),
    h("pre.prompt", { dir: "auto" }, row.prompt_text ?? "Nhật ký đang ở chế độ chỉ lưu mã băm nên không có nội dung."),
    row.decision === "ALLOW" ? null : h("button", { type: "button", onclick: () => markBox(row) }, "Đánh dấu chặn nhầm (Đưa vào Allowlist)"),
    renderXray(row.xray, { incident: row.incident_id }));
}

function journal(box) {
  const body = h("tbody"), more = h("button", { type: "button", hidden: true }, "Xem thêm"), empty = h("p.empty", { hidden: true });
  const langs = h("select", { "aria-label": "Lọc theo ngôn ngữ", onchange: (e) => { filter.lang = e.target.value; load(); } });
  let next = "", seen = 0, timer;
  const line = (r) => h("tr", { onclick: (e) => { if (!e.target.closest("button")) act(() => open(r.id))(); } },
    h("td.nowrap", when(r.created_at)), h("td", r.lang_name),
    h("td.excerpt", h("button.link", { type: "button", dir: "auto", onclick: act(() => open(r.id)) }, r.excerpt ?? "(không lưu nội dung)")),
    h("td", badge(r.decision), r.output_action === "cut" ? h("small.t-bad", " câu trả lời bị cắt") : null), h("td.reason", r.reason_text), h("td.num", ms(r.ms_total)),
    h("td", r.decision === "BLOCK" ? h("button.small", { type: "button", title: "Đưa vào Allowlist", onclick: act(async () => markBox(await api("GET", `/api/logs/${r.id}`))) }, "Đánh dấu chặn nhầm") : null));
  async function load(append = false) {
    const mine = ++seen;
    const p = new URLSearchParams({ lang: filter.lang, decision: filter.decision, q: filter.q, cursor: append ? next : "" });
    if (filter.hours) p.set("from", String(Date.now() - filter.hours * 3600000));
    try {
      const d = await api("GET", `/api/logs?${p}`);
      if (mine !== seen) return;
      if (!append) body.replaceChildren();
      body.append(...d.rows.map(line));
      next = d.next ?? "";
      more.hidden = !next;
      empty.hidden = body.children.length > 0;
      empty.textContent = Object.values(filter).some(Boolean) ? "Không có lượt nào khớp bộ lọc." : "Chưa có lượt nào. Gửi thử vài câu ở Phòng Test.";
      langs.replaceChildren(h("option", { value: "" }, "Mọi ngôn ngữ"), ...d.langs.map((l) => h("option", { value: l.code, selected: l.code === filter.lang }, l.code === "unknown" ? l.name : `Tiếng ${l.name}`)));
    } catch (e) { toast(e.message, true); }
  }
  more.onclick = act(() => load(true));
  const pick = (label, key, options) => h("select", { "aria-label": label, onchange: (e) => { filter[key] = e.target.value; load(); } },
    options.map(([v, t]) => h("option", { value: v, selected: v === filter[key] }, t)));
  box.replaceChildren(h("div.row.wrap.filters", langs,
    pick("Lọc theo quyết định", "decision", [["", "Mọi quyết định"], ...Object.entries(DECISIONS).map(([k, d]) => [k, d.text])]),
    pick("Lọc theo thời gian", "hours", [["", "Mọi lúc"], ["24", "24 giờ qua"], ["168", "7 ngày qua"], ["720", "30 ngày qua"]]),
    h("input", { type: "search", "aria-label": "Tìm theo từ khoá hoặc mã sự cố", placeholder: "Từ khoá hoặc mã FW-", value: filter.q,
      oninput: (e) => { filter.q = e.target.value.trim(); clearTimeout(timer); timer = setTimeout(load, 300); } }),
    h("button", { type: "button", onclick: act(() => load()) }, "Tải lại")),
  h("div.scroll", h("table.logs", h("thead", h("tr", ["Thời gian", "Ngôn ngữ", "Trích đoạn", "Quyết định", "Lý do", "Quét", ""].map((t) => h("th", { scope: "col" }, t)))), body)), empty, more);
  load();
}

async function integration(box) {
  const [{ policy }, { upstreams }] = await Promise.all([api("GET", "/api/policy"), api("GET", "/api/upstream")]);
  const key = policy.require_key ? (await api("GET", "/api/access-key")).key : "khong-can";
  const url = `http://127.0.0.1:${live.health?.port ?? location.port}/v1`;
  const model = upstreams.find((u) => u.is_active).model ?? "ten-model-cua-ban";
  const python = `from openai import OpenAI

client = OpenAI(base_url="${url}", api_key="${key}")

stream = client.chat.completions.create(
    model="${model}",
    messages=[{"role": "user", "content": "Xin chào, bạn giúp được gì?"}],
    stream=True,
)
for chunk in stream:
    if chunk.choices:
        print(chunk.choices[0].delta.content or "", end="", flush=True)
`;
  const auth = policy.require_key ? ` -H "Authorization: Bearer ${key}"` : "";
  const curl = `curl ${url}/chat/completions -H "Content-Type: application/json"${auth} -d "{\\"model\\": \\"${model}\\", \\"messages\\": [{\\"role\\": \\"user\\", \\"content\\": \\"Hello\\"}]}"`;
  const block = (title, note, code) => h("section.card", h("div.row.between", h("h2", title),
    h("button.small", { type: "button", onclick: act(() => copy(code)) }, icon("copy"), "Chép")), h("p.muted", note), h("pre.code", { tabIndex: 0 }, code));
  box.replaceChildren(h("div.stack", h("p", "Đổi địa chỉ API trong ứng dụng của bạn sang ", h("code", url), " là mọi câu hỏi đi qua tường lửa. Phần còn lại giữ nguyên."),
    policy.require_key ? h("p.band.warn", icon("strict"), "Đoạn mã dưới có khoá truy cập thật. Đừng gửi cho người lạ.") : null,
    block("Python", "Cần cài thư viện bằng lệnh pip install openai.", python),
    block("cURL", "Dán vào Command Prompt (cmd) hoặc Git Bash.", curl)));
}

export function mount(main, sub) {
  const box = h("div");
  const tab = (id, text) => h("a", { href: `#nhatky/${id}`, "aria-current": sub === id ? "page" : null }, text);
  main.replaceChildren(h("div.screen", h("h1", "Nhật ký và Tích hợp"), h("nav.tabs", { "aria-label": "Phần" }, tab("nhatky", "Nhật ký"), tab("tichhop", "Tích hợp vào ứng dụng")), box));
  if (sub === "tichhop") integration(box).catch((e) => toast(e.message, true));
  else journal(box);
}
