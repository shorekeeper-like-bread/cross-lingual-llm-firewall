// Chạy trước khi vẽ trang để không bị nháy sai màu.
{
  const meta = document.querySelector('meta[name="color-scheme"]');
  let saved = null;
  try { saved = localStorage.getItem("color-scheme"); } catch { /* trình duyệt chặn lưu thì theo hệ thống */ }
  if (saved === "light" || saved === "dark") meta.content = saved;
}
