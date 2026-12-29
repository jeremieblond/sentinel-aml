import { h, svg, int, eur, day, table } from "./ui.js";

export function bars(items) {
  const top = Math.max(1, ...items.map((i) => i.value));
  return h("div", { class: "bars" }, items.map((i) => h("div", { class: "bar" },
    h("div", { class: "lab" }, h("span", {}, i.label), h("b", {}, int(i.value))),
    h("div", { class: "track" }, h("span", { style: { width: `${(100 * i.value) / top}%`, background: i.color } })))));
}

function niceStep(max) {
  const raw = max / 4, power = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 5, 10].map((m) => m * power).find((s) => s >= raw);
}

// Weekly transactions as stacked columns: other transactions, then those in an alert.
export function weekly(weeks) {
  if (!weeks.length) return h("div", { class: "empty" }, "No transactions yet. Import a file to start.");
  const W = 720, H = 285, left = 34, bottom = 24, topPad = 8;
  const step = Math.max(1, niceStep(Math.max(...weeks.map((w) => w.transactions))));
  const max = Math.max(1, Math.ceil(Math.max(...weeks.map((w) => w.transactions)) / step)) * step;
  const band = (W - left) / weeks.length, width = Math.min(24, Math.max(3, band - 3));
  const y = (v) => topPad + (H - topPad - bottom) * (1 - v / max);
  const picture = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img",
    "aria-label": "Transactions per week, with the part that belongs to an alert. The table below gives every value." });
  for (let v = 0; v <= max; v += step) {
    const label = svg("text", { x: left - 7, y: y(v) + 4, "text-anchor": "end" }); label.textContent = int(v);
    picture.append(svg("line", { x1: left, x2: W, y1: y(v), y2: y(v), stroke: "#e5e9f1" }), label);
  }
  const tip = h("div", { class: "tip", hidden: true });
  const box = h("div", { class: "chart" }, picture, tip);
  let month = "";
  weeks.forEach((w, i) => {
    const x = left + band * i + (band - width) / 2;
    const other = w.transactions - w.flagged, gap = w.flagged && other ? 2 : 0;
    const column = (from, to, color, rounded) => {
      const y1 = y(to), y0 = y(from), r = rounded ? Math.min(4, width / 2, y0 - y1) : 0;
      return svg("path", { fill: color, d: `M${x} ${y0}V${y1 + r}Q${x} ${y1} ${x + r} ${y1}H${x + width - r}Q${x + width} ${y1} ${x + width} ${y1 + r}V${y0}Z` });
    };
    if (other) picture.append(column(0, other, "#b9c4da", !w.flagged));
    if (w.flagged) {
      const flagged = column(other, w.transactions, "#315efb", true);
      if (gap) flagged.setAttribute("transform", `translate(0 -${gap})`);
      picture.append(flagged);
    }
    const name = new Date(w.week + "T12:00:00").toLocaleDateString("en-GB", { month: "short" });
    if (name !== month && (weeks.length < 20 || i === 0 || band * i > 0)) {
      month = name;
      if (i < weeks.length - 2 || weeks.length < 20) {
        const label = svg("text", { x, y: H - 6 }); label.textContent = name; picture.append(label);
      }
    }
    const zone = svg("rect", { x: left + band * i, y: 0, width: band, height: H - bottom, fill: "transparent" });
    zone.addEventListener("pointerenter", () => {
      tip.replaceChildren(h("b", {}, "Week of " + day(w.week)), h("br"), `${int(w.transactions)} transactions`, h("br"),
        `${int(w.flagged)} in an alert`, h("br"), `${eur(w.volume_eur)} in total`);
      tip.hidden = false;
      const at = ((left + band * (i + 0.5)) / W) * box.clientWidth;
      tip.style.left = `${Math.min(Math.max(0, at - tip.offsetWidth / 2), box.clientWidth - tip.offsetWidth)}px`;
      tip.style.top = "0px";
    });
    picture.append(zone);
  });
  picture.addEventListener("pointerleave", () => { tip.hidden = true; });
  return h("div", {}, box, h("details", {}, h("summary", {}, "Show as a table"), table([
    { label: "Week of", cell: (w) => day(w.week) }, { label: "Transactions", num: true, cell: (w) => int(w.transactions) },
    { label: "In an alert", num: true, cell: (w) => int(w.flagged) }, { label: "Total", num: true, cell: (w) => eur(w.volume_eur) },
  ], [...weeks].reverse())));
}
