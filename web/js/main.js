// Điều hướng, thanh trạng thái, sáng tối.
import { bus, connect, h, icon, live } from "./api.js";
import * as dashboard from "./dashboard.js";
import * as logs from "./logs.js";
import * as playground from "./playground.js";
import * as settings from "./settings.js";

const SCREENS = { test: playground, bang: dashboard, cauhinh: settings, nhatky: logs };
const TITLES = { test: "Phòng Test", bang: "Bảng điều khiển", cauhinh: "Cấu hình", nhatky: "Nhật ký và Tích hợp" };
const main = document.getElementById("man-hinh");
let leave;

function route() {
  const [name, sub] = location.hash.slice(1).split("/");
  const id = SCREENS[name] ? name : "test";
  leave?.();
  leave = SCREENS[id].mount(main, sub || (id === "nhatky" ? "nhatky" : undefined));
  document.title = `${TITLES[id]} | Tường lửa AI`;
  document.querySelectorAll(".side nav a").forEach((a) => {
    a.hash === `#${id}` ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
    a.title = a.textContent;
  });
  main.parentElement.scrollTop = 0;
}

const LEVELS = { full: ["ok", "allow", "Đủ 4 lớp"], light: ["warn", "strict", "Chế độ nhẹ, chưa có máy dịch"], none: ["bad", "block", "Chưa có model, mọi câu bị bọc chặt"], loading: ["warn", "strict", "Đang nạp model"] };

function drawStatus() {
  const box = document.getElementById("status"), s = live.health;
  if (!s) return;
  if (!live.connected) {
    box.replaceChildren(h("span.badge.bad", icon("block"), "Mất kết nối với tường lửa, đang thử nối lại"));
    return;
  }
  const [cls, ic, text] = LEVELS[s.level], u = s.upstream;
  const llm = !u.model ? ["warn", "strict", "chưa chọn model"] : u.last_check_ok === 0 ? ["bad", "block", u.last_error ?? "không nối được"] : ["plain", "chat", u.model];
  box.replaceChildren(h(`a.badge.${cls}`, { href: "#cauhinh/model" }, icon(ic), text),
    h(`a.badge.${llm[0]}`, { href: "#cauhinh/llm" }, icon(llm[1]), h("span.clip1", `${u.name}: ${llm[2]}`)),
    h("a.badge.plain", { href: "#nhatky/tichhop" }, `Cổng ${s.port}`));
}

document.getElementById("theme").onclick = () => {
  const meta = document.querySelector('meta[name="color-scheme"]');
  const system = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  const now = meta.content === "light dark" ? system : meta.content;
  const next = now === "dark" ? "light" : "dark";
  meta.content = next === system ? "light dark" : next;
  try {
    next === system ? localStorage.removeItem("color-scheme") : localStorage.setItem("color-scheme", next);
  } catch { /* không lưu được thì chỉ đổi cho lần này */ }
};

addEventListener("hashchange", route);
bus.addEventListener("health", drawStatus);
bus.addEventListener("offline", drawStatus);
connect();
route();
