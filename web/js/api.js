// Công cụ dùng chung: dựng phần tử, gọi API, WebSocket, định dạng số.

/** h("button.main", {onclick}, "chữ", phầnTử). Chữ luôn vào trang dưới dạng text, không bao giờ là HTML. */
export function h(tag, props, ...children) {
  if (props instanceof Node || typeof props !== "object" || props === null || Array.isArray(props)) {
    children.unshift(props);
    props = {};
  }
  const [name, ...classes] = tag.split(".");
  const el = document.createElement(name || "div");
  if (classes.length) el.className = classes.join(" ");
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null) continue;
    if (k.startsWith("on") || (k in el && !["list", "form", "role"].includes(k))) el[k] = v;
    else if (v !== false) el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...children.flat(9).filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  svg.setAttribute("class", "i");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

export const DECISIONS = {
  ALLOW: { text: "Cho qua", cls: "ok", icon: "allow" },
  STRICT_PASS: { text: "Bọc chặt", cls: "warn", icon: "strict" },
  BLOCK: { text: "Chặn", cls: "bad", icon: "block" },
};

export function badge(decision) {
  const d = DECISIONS[decision];
  return h(`span.badge.${d.cls}`, icon(d.icon), d.text);
}

const nf = (digits) => new Intl.NumberFormat("vi-VN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
const n0 = nf(0), n1 = nf(1), n2 = nf(2);
export const int = (x) => n0.format(x);
export const dec = (x) => (x === null || x === undefined ? "không có" : n2.format(x));
export const ms = (x) => (x === null || x === undefined ? "không đo" : `${n0.format(x)} ms`);
export const pct = (x) => `${n1.format(x * 100)}%`;
export const size = (b) => (b >= 1e9 ? `${n2.format(b / 1e9)} GB` : `${n0.format(b / 1e6)} MB`);
export const when = (t) => new Date(t).toLocaleString("vi-VN", { dateStyle: "short", timeStyle: "medium" });

export class ApiError extends Error {}

async function read(res) {
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(data?.error?.message ?? `Tường lửa trả lỗi ${res.status}.`);
  return data;
}

async function reach(url, options) {
  try {
    return await fetch(url, options);
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new ApiError("Không nối được tới tường lửa. Kiểm tra cửa sổ run.bat còn mở không.");
  }
}

export async function api(method, url, body) {
  return read(await reach(url, {
    method, headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  }));
}

/** Gọi API trả SSE, đưa từng sự kiện cho `onEvent(tên, dữ liệu)`. */
export async function stream(url, body, onEvent, signal) {
  const res = await reach(url, {
    method: "POST", signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!res.ok) await read(res);
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read().catch((e) => {
      if (e.name === "AbortError") throw e;
      throw new ApiError("Mất kết nối với tường lửa giữa chừng. Kiểm tra cửa sổ run.bat còn mở không.");
    });
    if (done) return;
    buffer += value;
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop();
    for (const block of blocks) {
      const name = /^event: (.*)$/m.exec(block)?.[1];
      const data = /^data: (.*)$/m.exec(block)?.[1];
      if (name && data) onEvent(name, JSON.parse(data));
    }
  }
}

// Sự kiện từ máy chủ: health, model_progress, log_added. Màn hình nghe bằng bus.addEventListener.
export const bus = new EventTarget();
export const live = { health: null, connected: false };

export function connect(delay = 500) {
  const ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onopen = () => { live.connected = true; delay = 500; };
  ws.onmessage = (e) => {
    const { type, data } = JSON.parse(e.data);
    if (type === "health") live.health = data;
    bus.dispatchEvent(new CustomEvent(type, { detail: data }));
  };
  ws.onclose = () => {
    live.connected = false;
    bus.dispatchEvent(new CustomEvent("offline"));
    setTimeout(() => connect(Math.min(delay * 2, 8000)), delay);
  };
}

let toastTimer;
export function toast(text, bad = false) {
  const box = document.getElementById("toast");
  box.textContent = text;
  box.className = bad ? "show bad" : "show";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.className = ""; }, bad ? 7000 : 3500);
}

/** Bọc một thao tác bấm nút: khoá nút trong lúc chạy, lỗi thì hiện lên. */
export const act = (fn) => async (event) => {
  const el = event?.currentTarget;
  if (el) el.disabled = true;
  try {
    await fn(event);
  } catch (e) {
    toast(e.message, true);
    if (!(e instanceof ApiError)) console.error(e);
  } finally {
    if (el) el.disabled = false;
  }
};

export async function copy(text) {
  await navigator.clipboard.writeText(text);
  toast("Đã chép.");
}

/** Hộp thoại dùng thẻ dialog. Trả về phần tử để đóng bằng .close(). */
export function dialog(title, ...content) {
  const box = h("dialog", { "aria-label": title, closedby: "any" },
    h("div.dialog-head", h("h2", title), h("button.ghost", { type: "button", onclick: () => box.close() }, "Đóng")), ...content);
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    box.addEventListener("click", (e) => {
      const r = box.getBoundingClientRect();
      const inside = e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom;
      if (e.target === box && !inside) box.close();
    });
  }
  box.addEventListener("close", () => box.remove());
  document.body.append(box);
  box.showModal();
  return box;
}

/** Hỏi trước khi xoá. */
export function confirmBox(title, text, button, onYes) {
  const box = dialog(title, h("p", text), h("div.row.end",
    h("button.danger", { type: "button", onclick: act(async () => { await onYes(); box.close(); }) }, button)));
}
