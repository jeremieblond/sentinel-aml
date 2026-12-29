// Small DOM toolkit. Text always goes through textContent, never innerHTML, so
// uploaded content (names, payment references, PDF names) cannot inject markup.
export function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key === "style") Object.assign(node.style, value);
    else if (key in node && key !== "list" && key !== "form") node[key] = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

export function svg(tag, attributes = {}, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  node.append(...children.flat().filter(Boolean));
  return node;
}

export const eur = (n) => new Intl.NumberFormat("en-GB", { style: "currency", currency: "EUR", maximumFractionDigits: 0 }).format(n);
export const num = (n, digits = 2) => new Intl.NumberFormat("en-GB", { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(n);
export const int = (n) => new Intl.NumberFormat("en-GB").format(n);
export const day = (iso) => new Date(iso.slice(0, 10) + "T12:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
export const moment = (iso) => new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
export const tag = (text, style = text) => h("span", { class: `tag ${style}` }, text);
export const plural = (n, one, many = one + "s") => `${int(n)} ${n === 1 ? one : many}`;

let csrf = "";
export const setCsrf = (value) => { csrf = value || ""; };
export class ApiError extends Error { constructor(message, status) { super(message); this.status = status; } }

export async function api(path, { method = "GET", body, file } = {}) {
  const options = { method, headers: {}, credentials: "same-origin" };
  if (method !== "GET") options.headers["X-CSRF-Token"] = csrf;
  if (file) { options.body = new FormData(); options.body.append("file", file); }
  else if (method !== "GET") { options.headers["Content-Type"] = "application/json"; options.body = JSON.stringify(body ?? {}); }
  let response;
  try { response = await fetch("/api" + path, options); }
  catch { throw new ApiError("The server cannot be reached. Is it still running?", 0); }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(typeof data.detail === "string" ? data.detail : "The request failed.", response.status);
  return data;
}

let timer;
export function toast(message) {
  const box = document.getElementById("toast");
  box.textContent = message; box.hidden = false;
  clearTimeout(timer); timer = setTimeout(() => { box.hidden = true; }, 4500);
}

// Runs an action from a button: locks it meanwhile and shows any problem.
export async function busy(button, label, action) {
  const before = button.textContent;
  button.disabled = true; button.textContent = label;
  try { return await action(); }
  catch (error) { toast(error.message); return null; }
  finally { button.disabled = false; button.textContent = before; }
}

export function openDialog(...content) {
  const dialog = document.getElementById("dialog");
  dialog.replaceChildren(...content); dialog.showModal();
  return () => dialog.close();
}

export function table(columns, rows, { rowProps, empty = "Nothing to show." } = {}) {
  return h("div", { class: "tablewrap" }, h("table", {},
    h("thead", {}, h("tr", {}, columns.map((c) => h("th", { class: c.num ? "num" : "", scope: "col" }, c.label)))),
    h("tbody", {}, rows.length ? rows.map((r) => h("tr", rowProps ? rowProps(r) : {},
      columns.map((c) => h("td", { class: c.num ? "num" : c.class || "" }, c.cell(r)))))
      : h("tr", {}, h("td", { class: "empty", colSpan: columns.length }, empty)))));
}
