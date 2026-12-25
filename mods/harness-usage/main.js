import { View, div, image } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import {
  agents,
  appHome,
  checking,
  closeOverlay,
  exec,
  openOverlay,
  props,
  setShared,
  shared,
  theme,
  window,
} from "herdr";

const DATA_KEY = "harness-usage.data";
const WIN_KEY = "harness-usage.window";
const DEFAULT_ORDER = ["claude", "codex", "antigravity"];
const POLL_MS = 45000;

function fmtUsd(v) {
  const n = Number(v || 0);
  if (n >= 100) return `$${n.toFixed(0)}`;
  return `$${n.toFixed(2)}`;
}

function fmtTokens(n) {
  const v = Number(n || 0);
  if (v >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (v >= 1e6) return `${(v / 1e6).toFixed(1)}M`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(0)}k`;
  return String(v);
}

function fmtReset(resetsAt) {
  if (!resetsAt) return "";
  const secs = Math.floor(resetsAt - Date.now() / 1000);
  if (secs <= 0) return "reset";
  const d = Math.floor(secs / 86400);
  const h = Math.floor((secs % 86400) / 3600);
  const m = Math.floor((secs % 3600) / 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${m}m`;
  return `${Math.max(1, m)}m`;
}

function fmtAge(ts) {
  if (!ts) return "never";
  const secs = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (secs < 10) return "just now";
  if (secs < 60) return `${secs}s ago`;
  const mins = Math.floor(secs / 60);
  if (mins < 60) return `${mins}m ago`;
  return `${Math.floor(mins / 60)}h ago`;
}

function quotaColor(t, usedPct) {
  if (usedPct >= 85) return t.blocked;
  if (usedPct >= 60) return t.working;
  return t.done;
}

function cacheColor(t, hitPct) {
  if (hitPct === null || hitPct === undefined) return t.dim;
  if (hitPct >= 85) return t.done;
  if (hitPct >= 70) return t.working;
  return t.blocked;
}

export default class HarnessUsage extends View {
  init(_p, cx) {
    this.loading = false;
    this.error = null;
    this.paused = false;
    this.timerStarted = false;
    this.panelW = 540;
    this.panelH = 0;
    this.focusId = props()?.focus ?? null;

    if (checking()) return;

    this.startTimer(cx);
    const existing = shared(DATA_KEY);
    if (!existing || !this.isPanel()) {
      this.refresh(cx, false);
    }
  }

  isPanel() {
    const p = props();
    if (p?.view === "bar") return false;
    if (p?.overlay || p?.view === "panel") return true;
    // Adapt automatically if a user mounts this mod into a tall sidebar/pane.
    return this.panelH > 120;
  }

  pythonBin() {
    return window()?.platform === "windows" ? "python" : "python3";
  }

  startTimer(cx) {
    if (this.timerStarted || Boolean(props()?.overlay)) return;
    this.timerStarted = true;
    cx.timer.every(POLL_MS, (cx) => {
      if (window()?.visible === false) {
        this.paused = true;
        return;
      }
      this.refresh(cx, false);
    });
  }

  refresh(cx, force = false) {
    if (this.loading) return;
    this.loading = true;
    this.error = null;
    cx.notify();

    const sep = window()?.platform === "windows" ? "\\" : "/";
    const script = [appHome(), "mods", "harness-usage", "collector.py"].join(sep);
    const args = force ? [script, "--refresh"] : [script];

    cx.spawn(async (cx) => {
      try {
        const res = await exec(this.pythonBin(), args, { timeout: 15000 });
        if (res.code === 0 && res.stdout.trim()) {
          const parsed = JSON.parse(res.stdout.trim());
          setShared(DATA_KEY, parsed);
          this.error = null;
        } else {
          this.error = (res.stderr || `exit ${res.code}`).trim().slice(0, 120);
        }
      } catch (err) {
        this.error = String(err).slice(0, 120);
      } finally {
        this.loading = false;
        cx.notify();
      }
    });
  }

  openPanel(focusId) {
    openOverlay({
      mod: "harness-usage",
      kind: "popup",
      width: 540,
      height: 710,
      at: "pointer",
      props: { view: "panel", focus: focusId ?? null },
    });
  }

  visibleOrder(data) {
    const order = Array.isArray(data?.order) ? data.order : DEFAULT_ORDER;
    const harnesses = data?.harnesses ?? {};
    const present = order.filter((id) => harnesses[id]?.present);
    return present.length > 0 ? present : order.filter((id) => harnesses[id]);
  }

  progressBar(t, usedPct, widthPx, heightPx = 5) {
    const clamped = Math.max(0, Math.min(100, Number(usedPct || 0)));
    const fillW = clamped <= 0 ? 0 : Math.max(3, Math.round((widthPx * clamped) / 100));
    const color = quotaColor(t, clamped);
    return h_flex()
      .w(widthPx)
      .h(heightPx)
      .rounded_full()
      .bg(t.border)
      .overflow_hidden()
      .when(fillW > 0, (el) => el.child(div().h_full().w(fillW).rounded_full().bg(color)));
  }

  renderBar(cx) {
    const t = theme();
    if (this.paused && window()?.visible !== false && !checking()) {
      this.paused = false;
      this.refresh(cx, false);
    }

    const data = shared(DATA_KEY);
    const harnesses = data?.harnesses ?? {};
    const totals = data?.totals;
    const ids = data ? this.visibleOrder(data) : DEFAULT_ORDER;

    const pill = (id) => {
      const h = harnesses[id];
      if (!h) {
        return h_flex()
          .id(`bar-${id}`)
          .h(22)
          .px(7)
          .gap(6)
          .rounded(6)
          .items_center()
          .text_color(t.dim)
          .child(id);
      }

      const q5 = h.quota?.five_hour;
      const w5 = h.windows?.["5h"] ?? {};
      const w7 = h.windows?.["7d"] ?? {};
      const hasQuota = q5 !== null && q5 !== undefined;

      return h_flex()
        .id(`bar-${id}`)
        .h(22)
        .px(7)
        .gap(6)
        .rounded(6)
        .items_center()
        .cursor_pointer()
        .hover((s) => s.bg(t.hover))
        .on_click(() => this.openPanel(id))
        .child(image(h.icon).size(13))
        .child(div().text_color(t.foreground).font_medium().child(h.short))
        .when(hasQuota, (el) =>
          el
            .child(this.progressBar(t, q5.used_pct, 36, 5))
            .child(
              div()
                .text_color(quotaColor(t, q5.used_pct))
                .font_medium()
                .child(`${Math.round(q5.used_pct)}%`)
            )
            .child(div().text_color(t.dim).child(`· ${fmtUsd(w5.usd)}`))
        )
        .when(!hasQuota, (el) =>
          el
            .child(
              div()
                .size(6)
                .rounded_full()
                .bg(cacheColor(t, w5.cache_hit_pct ?? w7.cache_hit_pct))
            )
            .child(div().text_color(t.foreground).child(fmtUsd(w5.usd)))
            .when(w5.cache_hit_pct !== null && w5.cache_hit_pct !== undefined, (el2) =>
              el2.child(div().text_color(t.dim).child(`${Math.round(w5.cache_hit_pct)}% cache`))
            )
        );
    };

    return h_flex()
      .id("bar-root")
      .size_full()
      .px(10)
      .gap(6)
      .items_center()
      .bg(t.chrome)
      .border_t(1)
      .border_color(t.border)
      .text_size(11.5)
      .text_color(t.muted)
      .on_size_change((size, cx) => {
        const h = Math.round(size.height);
        if (Math.abs(h - this.panelH) > 4) {
          this.panelH = h;
          cx.notify();
        }
      })
      .child(
        h_flex()
          .gap(4)
          .items_center()
          .children(ids.map(pill))
      )
      .child(div().flex_1())
      .when(Boolean(this.error), (el) =>
        el.child(
          div()
            .id("bar-err")
            .px(6)
            .text_color(t.blocked)
            .cursor_pointer()
            .on_click(() => this.openPanel(null))
            .child("usage err")
        )
      )
      .when(Boolean(totals), (el) =>
        el.child(
          h_flex()
            .id("bar-total")
            .h(22)
            .px(8)
            .gap(6)
            .rounded(6)
            .items_center()
            .cursor_pointer()
            .hover((s) => s.bg(t.hover))
            .on_click(() => this.openPanel(null))
            .child(div().text_color(t.dim).child("7d API eq"))
            .child(div().text_color(t.foreground).font_medium().child(fmtUsd(totals["7d_usd"])))
            .when(totals["7d_cache_saved_usd"] > 0, (el2) =>
              el2.child(
                div()
                  .text_color(t.done)
                  .child(`saved ${fmtUsd(totals["7d_cache_saved_usd"])}`)
              )
            )
        )
      )
      .child(
        h_flex()
          .id("bar-refresh")
          .size(22)
          .rounded(6)
          .items_center()
          .justify_center()
          .cursor_pointer()
          .text_color(this.loading ? t.accent : t.dim)
          .hover((s) => s.bg(t.hover).text_color(t.foreground))
          .on_click((_e, cx) => this.refresh(cx, true))
          .child(this.loading ? "…" : "↻")
      );
  }

  quotaRow(t, label, win, barWidth) {
    if (!win) return null;
    const resetTxt = win.reset_passed
      ? "reset"
      : win.resets_at
        ? `resets ${fmtReset(win.resets_at)}`
        : "";
    return v_flex()
      .gap(4)
      .child(
        h_flex()
          .items_center()
          .justify_between()
          .text_size(11.5)
          .child(
            h_flex()
              .gap(8)
              .items_center()
              .child(div().text_color(t.muted).child(label))
              .child(
                div()
                  .text_color(quotaColor(t, win.used_pct))
                  .font_semibold()
                  .child(`${win.used_pct.toFixed(1)}% used`)
              )
              .child(div().text_color(t.dim).child(`(${win.remaining_pct.toFixed(0)}% left)`))
          )
          .child(div().text_color(t.dim).child(resetTxt))
      )
      .child(this.progressBar(t, win.used_pct, barWidth, 6));
  }

  harnessCard(t, h, winKey) {
    const focused = this.focusId === h.id;
    const w = h.windows?.[winKey] ?? {};
    const q = h.quota ?? {};
    const has5h = Boolean(q.five_hour);
    const hasWk = Boolean(q.weekly);
    const barW = Math.max(200, Math.round((this.panelW || 540) - 54));
    const models = (h.models_7d ?? []).slice(0, 3);

    return v_flex()
      .id(`card-${h.id}`)
      .w_full()
      .p(11)
      .gap(8)
      .rounded(9)
      .bg(t.surface)
      .border(1)
      .border_color(focused ? t.accent : t.border)
      .child(
        h_flex()
          .items_center()
          .justify_between()
          .child(
            h_flex()
              .gap(8)
              .items_center()
              .child(image(h.icon).size(15))
              .child(div().text_size(13).font_semibold().text_color(t.foreground).child(h.name))
              .when(Boolean(q.plan), (el) =>
                el.child(
                  div()
                    .px(6)
                    .py(1)
                    .rounded(4)
                    .bg(t.raised)
                    .text_size(10.5)
                    .text_color(t.muted)
                    .child(String(q.plan).toUpperCase())
                )
              )
          )
          .child(
            h_flex()
              .gap(8)
              .items_center()
              .text_size(12)
              .child(div().text_color(t.foreground).font_semibold().child(fmtUsd(w.usd)))
              .child(div().text_color(t.dim).child(`${w.requests ?? 0} req`))
          )
      )
      .when(has5h, (el) => el.child(this.quotaRow(t, "5-hour window", q.five_hour, barW)))
      .when(hasWk, (el) => el.child(this.quotaRow(t, "Weekly cap", q.weekly, barW)))
      .when(!has5h && !hasWk, (el) =>
        el.child(
          h_flex()
            .px(8)
            .py(5)
            .rounded(6)
            .bg(t.raised)
            .text_size(11)
            .text_color(t.muted)
            .child(q.note ?? "Live subscription % unavailable — showing local log telemetry")
        )
      )
      .when(Boolean(q.secondary_pool), (el) => {
        const sp = q.secondary_pool;
        const p5 = sp.five_hour ? `${Math.round(sp.five_hour.used_pct)}%` : "—";
        const pwk = sp.weekly ? `${Math.round(sp.weekly.used_pct)}%` : "—";
        return el.child(
          div()
            .text_size(11)
            .text_color(t.dim)
            .child(`${sp.name}: ${p5} 5h · ${pwk} weekly`)
        );
      })
      .child(
        h_flex()
          .pt(2)
          .gap(12)
          .items_center()
          .text_size(11.5)
          .text_color(t.muted)
          .child(
            h_flex()
              .gap(4)
              .items_center()
              .child(div().text_color(t.dim).child("Cache"))
              .child(
                div()
                  .text_color(cacheColor(t, w.cache_hit_pct))
                  .font_medium()
                  .child(
                    w.cache_hit_pct !== null && w.cache_hit_pct !== undefined
                      ? `${w.cache_hit_pct}%`
                      : "—"
                  )
              )
          )
          .child(
            h_flex()
              .gap(4)
              .items_center()
              .child(div().text_color(t.dim).child("Saved"))
              .child(div().text_color(t.done).child(fmtUsd(w.cache_saved_usd)))
          )
          .child(
            h_flex()
              .gap(4)
              .items_center()
              .child(div().text_color(t.dim).child("Tokens"))
              .child(div().text_color(t.foreground).child(fmtTokens(w.total_tokens)))
          )
          .child(
            h_flex()
              .gap(4)
              .items_center()
              .child(div().text_color(t.dim).child("Out"))
              .child(div().text_color(t.foreground).child(fmtTokens(w.output)))
          )
      )
      .when(models.length > 0, (el) =>
        el.child(
          h_flex()
            .gap(6)
            .flex_wrap()
            .children(
              models.map((m) =>
                h_flex()
                  .px(6)
                  .py(2)
                  .gap(5)
                  .rounded(5)
                  .bg(t.raised)
                  .text_size(10.5)
                  .child(div().text_color(t.foreground).child(m.model))
                  .child(div().text_color(t.dim).child(`${Math.round(m.share_pct)}% · ${fmtUsd(m.usd)}`))
              )
            )
        )
      );
  }

  renderPanel(cx) {
    const t = theme();
    const data = shared(DATA_KEY);
    const winKey = shared(WIN_KEY) || "5h";
    const harnesses = data?.harnesses ?? {};
    const ids = this.visibleOrder(data);
    const liveAgents = agents().length;

    const sumWindow = (key) => {
      let usd = 0;
      let saved = 0;
      let reqs = 0;
      for (const id of ids) {
        const w = harnesses[id]?.windows?.[key];
        if (!w) continue;
        usd += Number(w.usd || 0);
        saved += Number(w.cache_saved_usd || 0);
        reqs += Number(w.requests || 0);
      }
      return { usd, saved, reqs };
    };

    const agg = sumWindow(winKey);
    const winBtn = (key, label) => {
      const active = winKey === key;
      return div()
        .id(`win-${key}`)
        .px(8)
        .py(3)
        .rounded(6)
        .text_size(11.5)
        .cursor_pointer()
        .bg(active ? t.selected : t.surface)
        .text_color(active ? t.foreground : t.muted)
        .when(active, (el) => el.font_semibold())
        .hover((s) => s.bg(t.hover).text_color(t.foreground))
        .on_click(() => setShared(WIN_KEY, key))
        .child(label);
    };

    const kpi = (label, value, sub, valueColor) =>
      v_flex()
        .flex_1()
        .p(9)
        .gap(2)
        .rounded(8)
        .bg(t.surface)
        .border(1)
        .border_color(t.border)
        .child(div().text_size(10.5).text_color(t.dim).child(label))
        .child(div().text_size(15).font_semibold().text_color(valueColor ?? t.foreground).child(value))
        .child(div().text_size(10.5).text_color(t.muted).child(sub));

    return v_flex()
      .id("panel-root")
      .size_full()
      .min_h(0)
      .p(14)
      .gap(10)
      .bg(t.popover)
      .text_color(t.foreground)
      .on_size_change((size, cx) => {
        const w = Math.round(size.width);
        const h = Math.round(size.height);
        if ((w > 100 && Math.abs(w - this.panelW) > 2) || Math.abs(h - this.panelH) > 4) {
          if (w > 100) this.panelW = w;
          this.panelH = h;
          cx.notify();
        }
      })
      .child(
        h_flex()
          .items_center()
          .justify_between()
          .child(
            v_flex()
              .gap(1)
              .child(div().text_size(14).font_semibold().child("Harness Usage"))
              .child(
                div()
                  .text_size(11)
                  .text_color(t.dim)
                  .child(
                    this.loading
                      ? "Refreshing local logs & CLI quotas…"
                      : `Updated ${fmtAge(data?.generated_at)}`
                  )
              )
          )
          .child(
            h_flex()
              .gap(4)
              .items_center()
              .child(winBtn("5h", "5h"))
              .child(winBtn("24h", "24h"))
              .child(winBtn("7d", "7d"))
              .child(
                div()
                  .id("panel-refresh")
                  .ml(4)
                  .px(7)
                  .py(3)
                  .rounded(6)
                  .bg(t.surface)
                  .text_size(11.5)
                  .text_color(this.loading ? t.accent : t.muted)
                  .cursor_pointer()
                  .hover((s) => s.bg(t.hover).text_color(t.foreground))
                  .on_click((_e, cx) => this.refresh(cx, true))
                  .child(this.loading ? "…" : "↻")
              )
              .when(Boolean(props()?.overlay), (el) =>
                el.child(
                  div()
                    .id("panel-close")
                    .px(7)
                    .py(3)
                    .rounded(6)
                    .bg(t.surface)
                    .text_size(11.5)
                    .text_color(t.muted)
                    .cursor_pointer()
                    .hover((s) => s.bg(t.hover).text_color(t.foreground))
                    .on_click(() => closeOverlay(props().overlay))
                    .child("×")
                )
              )
          )
      )
      .when(Boolean(this.error), (el) =>
        el.child(
          div()
            .p(8)
            .rounded(6)
            .bg(t.surface)
            .border(1)
            .border_color(t.blocked)
            .text_size(11.5)
            .text_color(t.blocked)
            .child(`Collector error: ${this.error}`)
        )
      )
      .child(
        h_flex()
          .gap(8)
          .child(kpi(`API-equiv (${winKey})`, fmtUsd(agg.usd), `${agg.reqs} requests`, t.foreground))
          .child(kpi(`Cache saved (${winKey})`, fmtUsd(agg.saved), `vs ${fmtUsd(agg.usd + agg.saved)} raw`, t.done))
          .child(kpi("Live Herdr agents", String(liveAgents), "running right now", t.accent))
      )
      .child(
        v_flex()
          .flex_1()
          .min_h(0)
          .gap(8)
          .overflow_y_scrollbar()
          .children(ids.map((id) => this.harnessCard(t, harnesses[id], winKey)))
          .when(!data, (el) =>
            el.child(
              div()
                .p(16)
                .text_size(12)
                .text_color(t.dim)
                .child("Collecting telemetry from installed coding harnesses…")
            )
          )
      );
  }

  render(cx) {
    return this.isPanel() ? this.renderPanel(cx) : this.renderBar(cx);
  }
}
