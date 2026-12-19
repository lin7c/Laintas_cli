# SPDX-License-Identifier: MIT
"""AI-PoW v2 minimalist portfolio renderer.

Single-screen, zero-dependency HTML dashboard for multi-project AI Proof of Work:
  1. Total project token usage (hero) with interactive hover/click Donut chart
     (Model / Source breakdown by default, with in-popover toggle to By Repo)
  2. Project maintenance duration (total span from earliest repo creation)
  3. Per-repository code volume & effectiveness (Feature Expansion / Normal Evolution / Rework)

Supports both offline standalone HTML (zero network requests) and live monitor mode
(polling /api/snapshot). Strictly renders sanitized metrics only; zero source code.
"""
import base64
import hashlib
import json

FAVICON = (
    "data:image/svg+xml,%3Csvg xmlns=&#39;http://www.w3.org/2000/svg&#39; viewBox=&#39;0 0 32 32&#39;%3E"
    "%3Crect width=&#39;32&#39; height=&#39;32&#39; rx=&#39;6&#39; fill=&#39;%23f7f6f2&#39;/%3E"
    "%3Cg transform=&#39;skewX(-14)&#39;%3E"
    "%3Crect x=&#39;11&#39; y=&#39;6&#39; width=&#39;6.5&#39; height=&#39;20&#39; fill=&#39;%232b5b2e&#39;/%3E"
    "%3Crect x=&#39;20.5&#39; y=&#39;12&#39; width=&#39;6.5&#39; height=&#39;14&#39; fill=&#39;%23161814&#39;/%3E"
    "%3C/g%3E%3C/svg%3E"
)

CSS = r"""
:root{
  --bg:#f7f6f2;
  --surface:#ffffff;
  --surface-tint:#f1efe8;
  --ink:#161814;
  --muted:#53584e;
  --subtle:#666b60;
  --line:#e2dfd5;
  --line-strong:#cbc6b8;
  --exp:#2b5b2e;
  --evo:#7f957a;
  --rew:#b84b23;
  --accent:#2b5b2e;
  --accent-soft:#e8f0e6;
  --focus:#2b5b2e;
  --sans:'IBM Plex Sans','Avenir Next','PingFang SC','Noto Sans CJK SC','Helvetica Neue',sans-serif;
  --mono:'IBM Plex Mono','SFMono-Regular',ui-monospace,Menlo,Consolas,monospace;
  --ease:cubic-bezier(0.16,1,0.3,1);
}
*{box-sizing:border-box}
html{background:var(--bg);color:var(--ink);font:14px/1.55 var(--sans);-webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility}
body{margin:0;min-height:100vh;background:var(--bg);color:var(--ink)}
::selection{background:var(--accent-soft);color:var(--ink)}
::-webkit-scrollbar{width:8px;height:8px}
::-webkit-scrollbar-track{background:var(--bg)}
::-webkit-scrollbar-thumb{background:var(--line-strong);border-radius:4px}
::-webkit-scrollbar-thumb:hover{background:var(--subtle)}
h1,h2,h3,p,ul{margin:0}
button,select{font:inherit;color:inherit}
button{cursor:pointer;background:none;border:0;padding:0}
:focus-visible{outline:2px solid var(--focus);outline-offset:3px;border-radius:4px}
.num{font-variant-numeric:tabular-nums}
.sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}

.wrap{max-width:1080px;margin:0 auto;padding:0 28px}

/* Top bar */
.topbar{border-bottom:1px solid var(--line);background:var(--bg)}
.topbar-inner{display:flex;align-items:center;justify-content:space-between;gap:16px;min-height:60px;flex-wrap:wrap;padding:10px 0}
.brand-group{display:flex;align-items:center;gap:14px;min-width:0}
.mark{display:inline-flex;align-items:flex-end;gap:3px;transform:skew(-14deg);flex-shrink:0}
.mark i{display:block;width:5px;height:16px;background:var(--accent);border-radius:1px}
.mark i:last-child{height:10px;background:var(--ink)}
.project-title{font:650 17px/1.2 var(--sans);letter-spacing:-0.015em;color:var(--ink)}
.project-select-wrap{position:relative;display:inline-flex;align-items:center}
.project-select{appearance:none;-webkit-appearance:none;background:transparent;border:1px solid var(--line);border-radius:8px;padding:5px 28px 5px 10px;font:650 16px/1.2 var(--sans);letter-spacing:-0.015em;color:var(--ink);cursor:pointer;transition:background .15s ease,border-color .15s ease}
.project-select:hover{background:var(--surface-tint);border-color:var(--line-strong)}
.project-select-wrap svg{position:absolute;right:8px;pointer-events:none;color:var(--muted)}
.meta-dot{width:3px;height:3px;border-radius:50%;background:var(--line-strong);flex-shrink:0}
.repo-count{font-size:13px;color:var(--muted);white-space:nowrap}

.status-bar{display:flex;align-items:center;gap:12px;font-size:12.5px;color:var(--subtle)}
.live-pill{display:inline-flex;align-items:center;gap:7px;color:var(--muted)}
.live-dot{width:7px;height:7px;border-radius:50%;background:var(--exp);position:relative;flex-shrink:0}
.live-dot.err{background:var(--rew)}
.icon-btn{display:inline-flex;align-items:center;gap:5px;padding:5px 10px;border:1px solid var(--line);border-radius:7px;background:var(--surface);color:var(--muted);font-size:12px;transition:border-color .15s ease,color .15s ease}
.icon-btn:hover{border-color:var(--line-strong);color:var(--ink)}
.icon-btn[disabled]{opacity:.55;cursor:wait}
.demo-tag{font-size:11.5px;color:var(--muted);border:1px solid var(--line-strong);border-radius:99px;padding:2px 9px}

/* Hero band: 2 primary metrics separated by a crisp architectural rule */
.hero{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(0,1fr);gap:0;padding:44px 0 42px;border-bottom:1px solid var(--line)}
.hero-tokens{padding-right:40px;position:relative}
.hero-maint{padding-left:40px;border-left:1px solid var(--line);display:flex;flex-direction:column;justify-content:space-between}
.metric-heading{font:500 13.5px/1.3 var(--sans);color:var(--muted);margin-bottom:14px;text-wrap:balance}

/* Token trigger & hover donut popover */
.token-trigger-wrap{position:relative;display:inline-block;max-width:100%}
.token-trigger{display:inline-flex;align-items:baseline;gap:12px;text-align:left;padding:4px 8px 6px 0;border-radius:10px;transition:color .18s var(--ease);position:relative}
.token-trigger:hover .token-figure,.token-trigger[aria-expanded="true"] .token-figure{color:var(--accent)}
.token-figure{font:600 clamp(44px,6vw,72px)/1.02 var(--mono);letter-spacing:-0.03em;color:var(--ink);transition:color .18s var(--ease)}
.token-unit{font:500 18px/1 var(--sans);color:var(--muted);letter-spacing:-0.01em}
.pie-cue{display:inline-flex;align-items:center;justify-content:center;width:26px;height:26px;border-radius:50%;border:1px solid var(--line-strong);color:var(--muted);align-self:center;margin-left:2px;transition:border-color .18s ease,color .18s ease,background .18s ease}
.token-trigger:hover .pie-cue,.token-trigger[aria-expanded="true"] .pie-cue{border-color:var(--accent);color:var(--accent);background:var(--accent-soft)}
.token-sub{margin-top:10px;font-size:13px;color:var(--subtle);display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.token-exact{font-family:var(--mono);font-size:12.5px;color:var(--muted)}
.hover-hint{text-decoration:underline;text-decoration-style:dotted;text-underline-offset:4px;text-decoration-color:var(--line-strong)}

/* Popover with invisible hover bridge */
.pie-popover{position:absolute;top:calc(100% + 4px);left:0;z-index:40;padding-top:10px;opacity:0;visibility:hidden;transform:translateY(6px) scale(0.985);transform-origin:top left;transition:opacity .22s var(--ease),transform .24s var(--ease),visibility .22s;pointer-events:none}
.token-trigger-wrap.open .pie-popover{opacity:1;visibility:visible;transform:translateY(0) scale(1);pointer-events:auto}
.pie-card{width:min(440px,calc(100vw - 36px));background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:18px 20px 20px;box-shadow:0 20px 44px -10px rgba(22,24,20,0.14),0 4px 12px -2px rgba(22,24,20,0.06)}
.pie-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:16px}
.pie-title{font:600 13px/1.2 var(--sans);color:var(--ink)}
.seg-tabs{display:inline-flex;background:var(--surface-tint);border-radius:8px;padding:2px;gap:2px}
.seg-tab{font:500 11.5px/1 var(--sans);color:var(--muted);padding:6px 10px;border-radius:6px;transition:background .15s ease,color .15s ease}
.seg-tab.active{background:var(--surface);color:var(--ink);box-shadow:0 1px 2px rgba(22,24,20,0.08)}
.pie-body{display:grid;grid-template-columns:138px minmax(0,1fr);gap:20px;align-items:center}
.donut-box{position:relative;width:138px;height:138px;flex-shrink:0}
.donut-box svg{width:138px;height:138px;display:block}
.donut-slice{cursor:pointer;transition:opacity .15s ease,stroke-width .18s var(--ease)}
.donut-slice.dim{opacity:.35}
.donut-slice.hot{stroke-width:21}
.donut-center{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;pointer-events:none;text-align:center;padding:18px}
.donut-center b{font:600 16px/1.15 var(--mono);color:var(--ink);letter-spacing:-0.02em}
.donut-center span{font-size:11px;color:var(--subtle);margin-top:2px;max-width:86px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pie-legend{list-style:none;padding:0;display:flex;flex-direction:column;gap:7px;min-width:0}
.pie-legend li{display:grid;grid-template-columns:10px minmax(0,1fr) auto auto;align-items:center;gap:8px;font-size:12.5px;padding:3px 6px;margin:0 -6px;border-radius:6px;cursor:default;transition:background .14s ease}
.pie-legend li.hot,.pie-legend li:hover{background:var(--surface-tint)}
.pie-swatch{width:8px;height:8px;border-radius:2px;flex-shrink:0}
.pie-name{color:var(--ink);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pie-share{font-family:var(--mono);font-size:12px;color:var(--muted);text-align:right}
.pie-val{font-family:var(--mono);font-size:11.5px;color:var(--subtle);text-align:right;min-width:44px}
.pie-empty{font-size:13px;color:var(--subtle);line-height:1.6;padding:6px 0}

/* Maintenance metric */
.maint-figure{font:600 clamp(34px,4.2vw,48px)/1.08 var(--mono);letter-spacing:-0.025em;color:var(--ink);display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.maint-unit{font:500 16px/1 var(--sans);color:var(--muted)}
.maint-human{margin-top:8px;font:500 15px/1.3 var(--sans);color:var(--muted)}
.maint-range{margin-top:12px;font-size:12.5px;color:var(--subtle);font-family:var(--mono)}

/* Repos section */
.repos-section{padding:36px 0 56px}
.repos-head{display:flex;align-items:baseline;justify-content:space-between;gap:16px;flex-wrap:wrap;margin-bottom:14px}
.repos-title-group{display:flex;align-items:baseline;gap:14px;flex-wrap:wrap}
.repos-head h2{font:600 18px/1.25 var(--sans);letter-spacing:-0.015em;color:var(--ink)}
.repos-summary{font-size:13px;color:var(--muted)}
.sort-group{display:inline-flex;align-items:center;gap:4px}
.sort-label{font-size:12px;color:var(--subtle);margin-right:4px}
.sort-btn{font-size:12px;color:var(--muted);padding:4px 9px;border-radius:6px;transition:background .15s ease,color .15s ease}
.sort-btn:hover{background:var(--surface-tint);color:var(--ink)}
.sort-btn.active{background:var(--ink);color:#fff}

.legend-strip{display:flex;align-items:center;gap:18px;flex-wrap:wrap;font-size:12px;color:var(--muted);margin-bottom:16px}
.legend-item{display:inline-flex;align-items:center;gap:6px}
.legend-item i{display:inline-block;width:9px;height:9px;border-radius:2px}

/* Architectural table */
.repo-list{border-top:1px solid var(--line-strong)}
.repo-cols{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(140px,0.75fr) minmax(240px,1.3fr);gap:20px;align-items:center;padding:10px 12px;border-bottom:1px solid var(--line);font-size:12px;font-weight:500;color:var(--subtle)}
.repo-cols .col-code{text-align:right}
.repo-row-wrap{border-bottom:1px solid var(--line)}
.repo-row{width:100%;display:grid;grid-template-columns:minmax(0,1.25fr) minmax(140px,0.75fr) minmax(240px,1.3fr);gap:20px;align-items:center;padding:18px 12px;text-align:left;transition:background .15s ease}
.repo-row:hover{background:var(--surface-tint)}
.repo-row[aria-expanded="true"]{background:var(--surface-tint)}

.repo-name-line{display:flex;align-items:center;gap:8px;min-width:0}
.repo-chevron{color:var(--subtle);transition:transform .2s var(--ease);flex-shrink:0}
.repo-row[aria-expanded="true"] .repo-chevron{transform:rotate(90deg);color:var(--ink)}
.repo-name{font:600 15px/1.3 var(--sans);color:var(--ink);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.repo-meta{margin-top:4px;padding-left:20px;font-size:12px;color:var(--subtle);display:flex;align-items:center;gap:8px;flex-wrap:wrap}

.code-col{text-align:right}
.code-loc{font:600 15px/1.3 var(--mono);color:var(--ink)}
.code-loc small{font:400 12px var(--sans);color:var(--muted);margin-left:3px}
.code-churn{margin-top:4px;font:400 12px/1.3 var(--mono);color:var(--subtle)}

.eff-col{min-width:0}
.eff-top{display:flex;align-items:baseline;justify-content:space-between;gap:10px;margin-bottom:7px}
.eff-pct{font:600 15px/1 var(--mono);color:var(--ink)}
.eff-parts{font-size:11.5px;color:var(--subtle);white-space:nowrap}
.eff-bar{display:flex;height:7px;border-radius:4px;overflow:hidden;background:var(--line);gap:1px}
.eff-seg{height:100%;transition:width .35s var(--ease)}
.eff-seg.exp{background:var(--exp)}
.eff-seg.evo{background:var(--evo)}
.eff-seg.rew{background:var(--rew)}

/* Inline detail drawer (no modal, no separate page, zero source paths) */
.repo-drawer{display:none;padding:0 16px 20px 32px;background:var(--surface-tint)}
.repo-drawer.open{display:block}
.drawer-grid{display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,1fr);gap:28px;padding-top:14px;border-top:1px dashed var(--line-strong)}
.drawer-block h3{font:600 12px/1.3 var(--sans);color:var(--muted);margin-bottom:10px}
.kv-list{display:flex;flex-direction:column;gap:6px}
.kv-row{display:flex;justify-content:space-between;align-items:baseline;gap:12px;font-size:12.5px;color:var(--muted)}
.kv-row b{font:500 12.5px var(--mono);color:var(--ink)}
.kv-row b.rew-ink{color:var(--rew)}
.kv-row b.exp-ink{color:var(--exp)}
.mini-stack{display:flex;height:6px;border-radius:3px;overflow:hidden;background:var(--line);gap:1px;margin-bottom:10px}
.mini-legend{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:12px;color:var(--muted)}
.mini-legend span{display:inline-flex;align-items:center;gap:5px}
.mini-legend i{width:7px;height:7px;border-radius:2px;display:inline-block}
.drawer-note{margin-top:10px;font-size:11.5px;color:var(--subtle);line-height:1.5}

.empty-state{padding:48px 0;text-align:center;color:var(--muted);font-size:14px}
.empty-state p{margin-top:6px;font-size:12.5px;color:var(--subtle)}

/* Footer */
.foot{border-top:1px solid var(--line);padding:18px 0 36px;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;font-size:12px;color:var(--subtle)}

@media(max-width:860px){
  .wrap{padding:0 18px}
  .hero{grid-template-columns:1fr;padding:30px 0 28px;gap:28px}
  .hero-tokens{padding-right:0}
  .hero-maint{padding-left:0;padding-top:24px;border-left:0;border-top:1px solid var(--line)}
  .repo-cols{display:none}
  .repo-row{grid-template-columns:1fr;gap:12px;padding:16px 2px}
  .code-col{text-align:left;padding-left:20px;display:flex;align-items:baseline;gap:12px}
  .code-churn{margin-top:0}
  .eff-col{padding-left:20px}
  .drawer-grid{grid-template-columns:1fr;gap:18px}
  .repo-drawer{padding-left:20px}
}
@media(max-width:480px){
  .pie-body{grid-template-columns:1fr;justify-items:center}
  .pie-legend{width:100%}
  .eff-top{flex-wrap:wrap;gap:4px 10px}
}
@media(prefers-reduced-motion:reduce){
  .pie-popover,.donut-slice,.repo-chevron,.eff-seg{transition:none}
}
"""

JS_PORTFOLIO = r"""
(() => {
  const initialData = JSON.parse(document.getElementById('aipow-data').textContent);
  const liveCfg = JSON.parse(document.getElementById('aipow-live').textContent || 'null');
  const COLORS = ['#2b5b2e', '#3c6e8f', '#b84b23', '#7a6394', '#b07b26', '#5a6e63', '#8c7d6b'];

  let state = {
    data: initialData,
    projectId: initialData.active_project || (initialData.projects[0] && initialData.projects[0].id) || null,
    sortBy: 'default',
    pieMode: 'source',
    piePinned: false,
    pieHovering: false,
    pieFocusIdx: -1,
    expandedRepos: new Set(),
    liveError: false,
    refreshing: false
  };

  const $ = sel => document.querySelector(sel);
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

  function fmtTokens(n) {
    const x = Number(n || 0);
    if (x >= 1e9) return (x / 1e9).toFixed(2).replace(/\.?0+$/, '') + 'B';
    if (x >= 1e6) return (x / 1e6).toFixed(x >= 1e8 ? 1 : 2).replace(/\.?0+$/, '') + 'M';
    if (x >= 1e3) return (x / 1e3).toFixed(x >= 1e5 ? 0 : 1).replace(/\.?0+$/, '') + 'k';
    return x.toLocaleString('en-US');
  }

  function fmtLoc(n) {
    const x = Number(n || 0);
    if (x >= 1e6) return (x / 1e6).toFixed(2) + 'M';
    if (x >= 1e3) return (x / 1e3).toFixed(x >= 1e5 ? 0 : 1) + 'k';
    return x.toLocaleString('en-US');
  }

  function fmtSpanHuman(days) {
    const d = Math.max(0, Number(days || 0));
    if (d === 0) return 'New';
    if (d < 30) return d + (d === 1 ? ' day' : ' days');
    const years = Math.floor(d / 365);
    const months = Math.floor((d % 365) / 30);
    if (years > 0 && months > 0) return years + 'y ' + months + 'mo';
    if (years > 0) return years + (years === 1 ? ' year' : ' years');
    return months + (months === 1 ? ' month' : ' months');
  }

  function fmtDate(iso) {
    return iso ? String(iso).slice(0, 10) : '—';
  }

  function activeProject() {
    const list = state.data.projects || [];
    return list.find(p => p.id === state.projectId) || list[0] || null;
  }

  function pieItems(proj) {
    if (!proj) return [];
    if (state.pieMode === 'agent') {
      return (proj.tokens.by_agent || []).map(a => ({label: a.label, tokens: a.tokens, share: a.share}));
    }
    if (state.pieMode === 'repo') {
      return (proj.tokens.by_repo || []).map(r => ({label: r.name, tokens: r.tokens, share: r.share}));
    }
    return (proj.tokens.by_source || []).map(s => ({label: s.label, tokens: s.tokens, share: s.share}));
  }

  function donutSvg(items) {
    const r = 50, cx = 69, cy = 69, stroke = 17;
    const circ = 2 * Math.PI * r;
    const gap = items.length > 1 ? 1.8 : 0;
    let offset = 0;
    const arcs = items.map((item, idx) => {
      const share = Math.max(0, Number(item.share || 0));
      const rawLen = share * circ;
      const len = Math.max(share > 0 ? 1.5 : 0, rawLen - gap);
      const dash = `${len.toFixed(2)} ${(circ - len).toFixed(2)}`;
      const dashOffset = (-offset).toFixed(2);
      offset += rawLen;
      const color = COLORS[idx % COLORS.length];
      const hot = state.pieFocusIdx === idx;
      const dim = state.pieFocusIdx >= 0 && !hot;
      return `<circle class="donut-slice${hot ? ' hot' : ''}${dim ? ' dim' : ''}" data-idx="${idx}" cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${color}" stroke-width="${stroke}" stroke-dasharray="${dash}" stroke-dashoffset="${dashOffset}"><title>${esc(item.label)}: ${(share * 100).toFixed(1)}% (${fmtTokens(item.tokens)})</title></circle>`;
    }).join('');
    return `<svg viewBox="0 0 138 138" role="img" aria-label="Token source distribution donut chart"><g transform="rotate(-90 ${cx} ${cy})"><circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="#ebe8de" stroke-width="${stroke}"/>${arcs}</g></svg>`;
  }

  function renderPieCard(proj) {
    const items = pieItems(proj);
    const total = proj ? Number(proj.tokens.total || 0) : 0;
    const focus = state.pieFocusIdx >= 0 && items[state.pieFocusIdx] ? items[state.pieFocusIdx] : null;
    const centerMain = focus ? (focus.share * 100).toFixed(1).replace(/\.0$/, '') + '%' : fmtTokens(total);
    const centerSub = focus ? focus.label : (state.pieMode === 'agent' ? 'By agent' : state.pieMode === 'repo' ? 'By repo' : 'By model');

    const body = items.length ? `
      <div class="pie-body">
        <div class="donut-box">
          ${donutSvg(items)}
          <div class="donut-center">
            <b class="num">${esc(centerMain)}</b>
            <span>${esc(centerSub)}</span>
          </div>
        </div>
        <ul class="pie-legend">
          ${items.map((item, idx) => `
            <li data-idx="${idx}" class="${state.pieFocusIdx === idx ? 'hot' : ''}">
              <span class="pie-swatch" style="background:${COLORS[idx % COLORS.length]}"></span>
              <span class="pie-name" title="${esc(item.label)}">${esc(item.label)}</span>
              <span class="pie-share num">${(item.share * 100).toFixed(1)}%</span>
              <span class="pie-val num">${esc(fmtTokens(item.tokens))}</span>
            </li>`).join('')}
        </ul>
      </div>` : `<p class="pie-empty">No token usage recorded yet. Run <code>aipow init</code> or enable <code>--scan-agents</code> to aggregate model and agent usage.</p>`;

    return `
      <div class="pie-card">
        <div class="pie-head">
          <span class="pie-title">Token Breakdown</span>
          <div class="seg-tabs" role="tablist" aria-label="Token breakdown view">
            <button type="button" class="seg-tab${state.pieMode === 'source' ? ' active' : ''}" data-pie-mode="source" role="tab" aria-selected="${state.pieMode === 'source'}">Models</button>
            <button type="button" class="seg-tab${state.pieMode === 'agent' ? ' active' : ''}" data-pie-mode="agent" role="tab" aria-selected="${state.pieMode === 'agent'}">Agents</button>
            <button type="button" class="seg-tab${state.pieMode === 'repo' ? ' active' : ''}" data-pie-mode="repo" role="tab" aria-selected="${state.pieMode === 'repo'}">Repos</button>
          </div>
        </div>
        ${body}
      </div>`;
  }

  function sortedRepos(repos) {
    const arr = [...(repos || [])];
    if (state.sortBy === 'loc') return arr.sort((a, b) => b.code.loc - a.code.loc || a.name.localeCompare(b.name));
    if (state.sortBy === 'eff') return arr.sort((a, b) => b.effectiveness.score_pct - a.effectiveness.score_pct || b.code.loc - a.code.loc);
    if (state.sortBy === 'tokens') return arr.sort((a, b) => b.tokens.total - a.tokens.total || b.code.loc - a.code.loc);
    return arr;
  }

  function renderRepoDrawer(repo) {
    const eff = repo.effectiveness;
    const rd = eff.rework_detail || {};
    const srcs = repo.tokens.by_source || [];
    const agents = repo.tokens.by_agent || [];
    const basisText = eff.basis === 'git+aipow'
      ? `Git + AI-PoW · ${eff.ai_pow_commits} sealed`
      : 'Git history';
    const agentLine = agents.length
      ? `<div class="kv-row"><span>Agents</span><b>${agents.map(a => `${esc(a.label)} ${Math.round(a.share * 100)}%`).join(' · ')}</b></div>`
      : '';
    const tokenBar = srcs.length
      ? `<div class="mini-stack">${srcs.map((s, i) => `<span style="width:${(s.share * 100).toFixed(2)}%;background:${COLORS[i % COLORS.length]}"></span>`).join('')}</div>
         <div class="mini-legend">${srcs.map((s, i) => `<span><i style="background:${COLORS[i % COLORS.length]}"></i>${esc(s.label)} ${(s.share * 100).toFixed(0)}%</span>`).join('')}</div>`
      : `<p class="drawer-note" style="margin-top:0">No token usage recorded for this repository yet.</p>`;

    return `
      <div class="drawer-grid">
        <div class="drawer-block">
          <h3>Effectiveness Breakdown (${esc(basisText)})</h3>
          <div class="kv-list">
            <div class="kv-row"><span>Feature expansion (net growth &amp; new modules)</span><b class="exp-ink">${eff.expansion_pct}%</b></div>
            <div class="kv-row"><span>Normal evolution (mature code updates)</span><b>${eff.evolution_pct}%</b></div>
            <div class="kv-row"><span>Rework (short-window churn &amp; reverts)</span><b class="rew-ink">${eff.rework_pct}%</b></div>
            <div class="kv-row"><span>Git 14-day rework share</span><b>${Number(rd.git_churn_pct || 0).toFixed(1)}%</b></div>
            ${rd.precommit_rework_pct !== null && rd.precommit_rework_pct !== undefined
              ? `<div class="kv-row"><span>AI-PoW pre-commit overwrite share</span><b>${Number(rd.precommit_rework_pct).toFixed(1)}%</b></div>` : ''}
          </div>
        </div>
        <div class="drawer-block">
          <h3>Repository Token Sources &amp; Timeline</h3>
          ${tokenBar}
          <div class="kv-list" style="margin-top:12px">
            ${agentLine}
            <div class="kv-row"><span>First commit</span><b>${esc(fmtDate(repo.maintenance.first_commit_at))}</b></div>
            <div class="kv-row"><span>Latest commit</span><b>${esc(fmtDate(repo.maintenance.last_commit_at))}</b></div>
            <div class="kv-row"><span>Source files / Commits</span><b>${repo.code.files.toLocaleString('en-US')} / ${repo.code.commits.toLocaleString('en-US')}</b></div>
          </div>
        </div>
      </div>`;
  }

  function render() {
    const projects = state.data.projects || [];
    const proj = activeProject();
    document.title = (proj ? proj.name + ' · ' : '') + 'AI-PoW';

    // Topbar
    const selector = projects.length > 1
      ? `<span class="project-select-wrap"><select class="project-select" id="project-select" aria-label="Switch project group">${projects.map(p => `<option value="${esc(p.id)}"${proj && p.id === proj.id ? ' selected' : ''}>${esc(p.name)}</option>`).join('')}</select><svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M4 6l4 4 4-4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg></span>`
      : `<span class="project-title">${esc(proj ? proj.name : 'AI-PoW')}</span>`;

    const statusRight = liveCfg
      ? `<span class="live-pill"><span class="live-dot${state.liveError ? ' err' : ''}"></span><span>${state.liveError ? 'Sync failed' : 'Live'} · ${esc(fmtDate(state.data.generated_at))} ${esc(String(state.data.generated_at || '').slice(11, 16))} UTC</span></span>
         <button type="button" class="icon-btn" id="refresh-btn"${state.refreshing ? ' disabled' : ''}>${state.refreshing ? 'Refreshing' : 'Refresh'}</button>`
      : `${state.data.demo ? '<span class="demo-tag">Sample data</span>' : ''}<span>Updated ${esc(fmtDate(state.data.generated_at))}</span>`;

    $('#topbar-inner').innerHTML = `
      <div class="brand-group">
        <span class="mark" aria-hidden="true"><i></i><i></i></span>
        ${selector}
        ${proj ? `<span class="meta-dot" aria-hidden="true"></span><span class="repo-count num">${proj.repo_count} ${proj.repo_count === 1 ? 'repo' : 'repos'}</span>` : ''}
      </div>
      <div class="status-bar">${statusRight}</div>`;

    if (!proj) {
      $('#main').innerHTML = `<div class="empty-state"><strong>No projects configured</strong><p>Run <code>aipow portfolio --dir ~/projects --scan-agents --html</code> to generate a report.</p></div>`;
      bindEvents();
      return;
    }

    const totalTok = Number(proj.tokens.total || 0);
    const isOpen = state.piePinned || state.pieHovering;
    const repos = sortedRepos(proj.repos);

    const rowsHtml = repos.length ? repos.map(repo => {
      const open = state.expandedRepos.has(repo.id);
      const eff = repo.effectiveness;
      const tokPart = repo.tokens.total > 0 ? `<span>${esc(fmtTokens(repo.tokens.total))} tok</span>` : '';
      return `
        <div class="repo-row-wrap">
          <button type="button" class="repo-row" data-repo-id="${esc(repo.id)}" aria-expanded="${open}">
            <div>
              <div class="repo-name-line">
                <svg class="repo-chevron" width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d="M4.2 2.5L7.8 6L4.2 9.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>
                <span class="repo-name">${esc(repo.name)}</span>
              </div>
              <div class="repo-meta num">
                <span>${esc(fmtSpanHuman(repo.maintenance.span_days))}</span>
                <span>·</span>
                <span>${repo.code.commits.toLocaleString('en-US')} commits</span>
                ${tokPart ? '<span>·</span>' + tokPart : ''}
              </div>
            </div>
            <div class="code-col">
              <div class="code-loc num">${esc(fmtLoc(repo.code.loc))}<small>LOC</small></div>
              <div class="code-churn num">+${esc(fmtLoc(repo.code.insertions))} / -${esc(fmtLoc(repo.code.deletions))}</div>
            </div>
            <div class="eff-col">
              <div class="eff-top">
                <span class="eff-pct num">${eff.score_pct}%</span>
                <span class="eff-parts num">Exp ${eff.expansion_pct}% · Evo ${eff.evolution_pct}% · Rework ${eff.rework_pct}%</span>
              </div>
              <div class="eff-bar" title="Feature expansion ${eff.expansion_pct}% / Normal evolution ${eff.evolution_pct}% / Rework ${eff.rework_pct}%">
                <span class="eff-seg exp" style="width:${eff.expansion_pct}%"></span>
                <span class="eff-seg evo" style="width:${eff.evolution_pct}%"></span>
                <span class="eff-seg rew" style="width:${eff.rework_pct}%"></span>
              </div>
            </div>
          </button>
          <div class="repo-drawer${open ? ' open' : ''}">${open ? renderRepoDrawer(repo) : ''}</div>
        </div>`;
    }).join('') : `<div class="empty-state"><strong>No repositories in this project group</strong></div>`;

    $('#main').innerHTML = `
      <section class="hero" aria-label="Core project metrics">
        <div class="hero-tokens">
          <h1 class="metric-heading">Total Project Tokens</h1>
          <div class="token-trigger-wrap${isOpen ? ' open' : ''}" id="token-trigger-wrap">
            <button type="button" class="token-trigger" id="token-trigger" aria-expanded="${isOpen}" aria-controls="pie-popover">
              <span class="token-figure num">${esc(fmtTokens(totalTok))}</span>
              <span class="token-unit">tokens</span>
              <span class="pie-cue" aria-hidden="true">
                <svg width="14" height="14" viewBox="0 0 16 16" fill="none"><circle cx="8" cy="8" r="6" stroke="currentColor" stroke-width="1.5"/><path d="M8 2v6h6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>
              </span>
            </button>
            <div class="pie-popover" id="pie-popover" role="region" aria-label="Token breakdown pie chart">
              ${renderPieCard(proj)}
            </div>
          </div>
          <div class="token-sub">
            <span class="token-exact num">${totalTok.toLocaleString('en-US')} tokens</span>
            <span class="meta-dot" aria-hidden="true"></span>
            <span class="hover-hint">Hover or click for breakdown</span>
          </div>
        </div>

        <div class="hero-maint">
          <div>
            <h2 class="metric-heading">Maintenance Span</h2>
            <div class="maint-figure num">${proj.maintenance.span_days.toLocaleString('en-US')}<span class="maint-unit">days</span></div>
            <div class="maint-human">${esc(fmtSpanHuman(proj.maintenance.span_days))}</div>
          </div>
          <div class="maint-range num">
            Since ${esc(fmtDate(proj.maintenance.first_commit_at))} · ${proj.maintenance.active_days.toLocaleString('en-US')} active days
          </div>
        </div>
      </section>

      <section class="repos-section" aria-label="Repository code volume and effectiveness">
        <div class="repos-head">
          <div class="repos-title-group">
            <h2>Repositories</h2>
            <span class="repos-summary num">${esc(fmtLoc(proj.code.loc))} LOC total · ${proj.effectiveness.score_pct}% effectiveness</span>
          </div>
          <div class="sort-group" role="group" aria-label="Sort repositories">
            <span class="sort-label">Sort</span>
            ${[['default','Default'],['tokens','Tokens'],['loc','LOC'],['eff','Effectiveness']].map(([k, lbl]) =>
              `<button type="button" class="sort-btn${state.sortBy === k ? ' active' : ''}" data-sort="${k}">${lbl}</button>`
            ).join('')}
          </div>
        </div>

        <div class="legend-strip">
          <span class="legend-item"><i style="background:var(--exp)"></i>Feature expansion</span>
          <span class="legend-item"><i style="background:var(--evo)"></i>Normal evolution</span>
          <span class="legend-item"><i style="background:var(--rew)"></i>Rework</span>
        </div>

        <div class="repo-list">
          <div class="repo-cols">
            <span>Repository / Lifespan</span>
            <span class="col-code">Code Volume (Net / Churn)</span>
            <span>Effectiveness</span>
          </div>
          ${rowsHtml}
        </div>
      </section>`;

    bindEvents();
  }

  function updatePieOnly() {
    const proj = activeProject();
    const pop = $('#pie-popover');
    if (pop && proj) {
      pop.innerHTML = renderPieCard(proj);
      bindPieInner();
    }
    const wrap = $('#token-trigger-wrap');
    const trig = $('#token-trigger');
    const open = state.piePinned || state.pieHovering;
    if (wrap) wrap.classList.toggle('open', open);
    if (trig) trig.setAttribute('aria-expanded', String(open));
  }

  let leaveTimer = null;

  function bindPieInner() {
    const pop = $('#pie-popover');
    if (!pop) return;
    pop.querySelectorAll('[data-pie-mode]').forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        state.pieMode = btn.getAttribute('data-pie-mode');
        state.pieFocusIdx = -1;
        state.piePinned = true;
        updatePieOnly();
      });
    });
    const hoverables = pop.querySelectorAll('[data-idx]');
    hoverables.forEach(el => {
      el.addEventListener('mouseenter', () => {
        const idx = Number(el.getAttribute('data-idx'));
        if (state.pieFocusIdx !== idx) {
          state.pieFocusIdx = idx;
          updatePieOnly();
        }
      });
      el.addEventListener('mouseleave', () => {
        if (state.pieFocusIdx !== -1) {
          state.pieFocusIdx = -1;
          updatePieOnly();
        }
      });
    });
  }

  function bindEvents() {
    const sel = $('#project-select');
    if (sel) {
      sel.addEventListener('change', () => {
        state.projectId = sel.value;
        state.piePinned = false;
        state.pieHovering = false;
        state.pieFocusIdx = -1;
        state.expandedRepos.clear();
        render();
      });
    }

    const wrap = $('#token-trigger-wrap');
    const trig = $('#token-trigger');
    if (wrap && trig) {
      wrap.addEventListener('mouseenter', () => {
        clearTimeout(leaveTimer);
        state.pieHovering = true;
        wrap.classList.add('open');
        trig.setAttribute('aria-expanded', 'true');
      });
      wrap.addEventListener('mouseleave', () => {
        leaveTimer = setTimeout(() => {
          state.pieHovering = false;
          state.pieFocusIdx = -1;
          if (!state.piePinned) {
            wrap.classList.remove('open');
            trig.setAttribute('aria-expanded', 'false');
          }
        }, 140);
      });
      trig.addEventListener('click', e => {
        e.stopPropagation();
        state.piePinned = !state.piePinned;
        if (!state.piePinned) state.pieHovering = false;
        updatePieOnly();
      });
    }
    bindPieInner();

    document.querySelectorAll('[data-sort]').forEach(btn => {
      btn.addEventListener('click', () => {
        state.sortBy = btn.getAttribute('data-sort');
        render();
      });
    });

    document.querySelectorAll('.repo-row[data-repo-id]').forEach(row => {
      row.addEventListener('click', () => {
        const id = row.getAttribute('data-repo-id');
        if (state.expandedRepos.has(id)) state.expandedRepos.delete(id);
        else state.expandedRepos.add(id);
        render();
      });
    });

    const refBtn = $('#refresh-btn');
    if (refBtn && liveCfg) {
      refBtn.addEventListener('click', () => fetchLive());
    }
  }

  document.addEventListener('click', e => {
    const wrap = $('#token-trigger-wrap');
    if (state.piePinned && wrap && !wrap.contains(e.target)) {
      state.piePinned = false;
      state.pieHovering = false;
      state.pieFocusIdx = -1;
      updatePieOnly();
    }
  });

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && (state.piePinned || state.pieHovering)) {
      state.piePinned = false;
      state.pieHovering = false;
      state.pieFocusIdx = -1;
      updatePieOnly();
    }
  });

  async function fetchLive() {
    if (!liveCfg || state.refreshing) return;
    state.refreshing = true;
    render();
    try {
      const res = await fetch(liveCfg.endpoint, {cache: 'no-store'});
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const next = await res.json();
      if (next && Array.isArray(next.projects)) {
        state.data = next;
        state.liveError = false;
      }
    } catch (_) {
      state.liveError = true;
    } finally {
      state.refreshing = false;
      render();
    }
  }

  render();
  if (liveCfg && Number(liveCfg.refresh_seconds) >= 5) {
    setInterval(fetchLive, Number(liveCfg.refresh_seconds) * 1000);
  }
})();
"""


def _safe_json(obj):
    return (
        json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def render_portfolio(snapshot, live=None):
    """Render the single-screen multi-project dashboard as self-contained HTML."""
    from ai_pow_portfolio import sanitize_snapshot

    clean = sanitize_snapshot(snapshot)
    payload = _safe_json(clean)
    live_json = _safe_json(live) if live else "null"
    script_hash = base64.b64encode(hashlib.sha256(JS_PORTFOLIO.encode("utf-8")).digest()).decode("ascii")
    connect_src = " connect-src 'self';" if live else ""
    csp = (
        f"default-src 'none';{connect_src} script-src 'sha256-{script_hash}'; "
        "style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'"
    )
    active = next((p for p in clean["projects"] if p["id"] == clean["active_project"]), None)
    if not active and clean["projects"]:
        active = clean["projects"][0]
    title_name = active["name"] if active else "AI-PoW"
    safe_title = (
        str(title_name)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")[:80]
    )

    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
        f'<link rel="icon" href="{FAVICON}">'
        f"<title>AI-PoW · AI Proof of Work for AI-Built Software — Laintas</title>"
        '<meta name="description" content="AI-PoW is the AI proof-of-work monitor for Laintas projects: token usage, code volume and effectiveness — expansion, evolution, rework — from Git history.">'
        '<meta name="keywords" content="AI-PoW, AI proof of work, AI work measurement, token usage, code effectiveness, rework, Git history analytics, Laintas">'
        '<link rel="canonical" href="https://ai-pow.laintas.com/">'
        '<meta property="og:type" content="website">'
        '<meta property="og:site_name" content="Laintas">'
        '<meta property="og:title" content="AI-PoW · AI Proof of Work for AI-Built Software — Laintas">'
        '<meta property="og:description" content="AI-PoW is the AI proof-of-work monitor for Laintas projects: token usage, code volume and effectiveness — expansion, evolution, rework — from Git history.">'
        '<meta property="og:url" content="https://ai-pow.laintas.com/">'
        '<meta property="og:image" content="https://laintas.com/og-image.png">'
        '<meta name="twitter:card" content="summary_large_image">'
        '<meta name="twitter:title" content="AI-PoW · AI Proof of Work for AI-Built Software — Laintas">'
        '<meta name="twitter:description" content="AI-PoW is the AI proof-of-work monitor for Laintas projects: token usage, code volume and effectiveness — expansion, evolution, rework — from Git history.">'
        '<meta name="twitter:image" content="https://laintas.com/og-image.png">'
        '<script type="application/ld+json">{"@context":"https://schema.org","@type":"WebApplication","name":"AI-PoW","url":"https://ai-pow.laintas.com/","applicationCategory":"DeveloperApplication","operatingSystem":"Web","description":"AI-PoW is the AI proof-of-work monitor for Laintas projects: token usage, code volume and effectiveness — expansion, evolution, rework — from Git history.","publisher":{"@type":"Organization","name":"Laintas","url":"https://laintas.com/"}}</script>'
        f"<style>{CSS}</style></head><body>"
        '<header class="topbar"><div class="wrap"><div class="topbar-inner" id="topbar-inner"></div></div></header>'
        '<main class="wrap" id="main"></main>'
        '<noscript><div class="wrap"><p class="empty-state">Enable JavaScript to view the dashboard, or use the aipow CLI for JSON output.</p></div></noscript>'
        '<footer class="wrap"><div class="foot"><span>AI-PoW</span><span>Aggregated metrics only · no source code or private paths</span></div></footer>'
        f'<script id="aipow-data" type="application/json">{payload}</script>'
        f'<script id="aipow-live" type="application/json">{live_json}</script>'
        f"<script>{JS_PORTFOLIO}</script></body></html>"
    )


def _legacy_to_portfolio(data):
    """Adapt a legacy single-repository index_data/report_data dict to the v2 portfolio schema."""
    if data.get("schema") == "aipow-portfolio-v2":
        return data
    name = str(data.get("project") or "repository")
    if data.get("kind") == "commit":
        cur = data.get("current") or {}
        summary = cur.get("summary") or {}
        models = summary.get("models") or {}
        by_src = []
        total_tok = 0
        for key, b in models.items():
            tok = int(b.get("input_tokens") or 0) + int(b.get("output_tokens") or 0) + int(b.get("cache_write_tokens") or 0)
            if tok > 0:
                total_tok += tok
                by_src.append({"label": key.split("/")[0], "tokens": tok, "share": 0.0})
        for s in by_src:
            s["share"] = round(s["tokens"] / total_tok, 4) if total_tok else 0.0
        art = ((cur.get("score") or {}).get("evidence") or {}).get("artifact") or {}
        ops = int(art.get("operations") or 0)
        ret = int(art.get("retained") or 0)
        rew = round((1 - ret / ops) * 100) if ops else 0
        exp = max(0, 100 - rew) if ops else 0
        diff = data.get("diff") or {}
        ins = int(diff.get("insertions") or 0)
        dels = int(diff.get("deletions") or 0)
        date = cur.get("date")
        repo = {
            "id": "repo",
            "name": name,
            "maintenance": {"first_commit_at": date, "last_commit_at": date, "span_days": 1 if date else 0, "active_days": 1 if date else 0},
            "code": {"loc": max(0, ins - dels), "files": int(diff.get("files") or 0), "insertions": ins, "deletions": dels, "commits": 1},
            "effectiveness": {"score_pct": exp, "expansion_pct": exp, "evolution_pct": 0, "rework_pct": rew,
                              "basis": "git+aipow" if ops else "git", "ai_pow_commits": 1,
                              "rework_detail": {"git_churn_pct": 0.0, "precommit_rework_pct": float(rew) if ops else None,
                                                "overwritten_pct": None, "reintroduced_pct": None}},
            "tokens": {"total": total_tok, "by_source": by_src},
        }
        return {
            "demo": bool(data.get("demo")),
            "projects": [{
                "id": "default", "name": name, "repo_count": 1,
                "tokens": {"total": total_tok, "by_source": by_src,
                           "by_repo": [{"id": "repo", "name": name, "tokens": total_tok, "share": 1.0}] if total_tok else []},
                "maintenance": repo["maintenance"], "code": repo["code"],
                "effectiveness": {"score_pct": exp, "expansion_pct": exp, "evolution_pct": 0, "rework_pct": rew},
                "repos": [repo],
            }],
        }

    # Legacy index_data shape
    lt = data.get("lifetime") or {}
    total_tok = int(lt.get("input_tokens") or 0) + int(lt.get("output_tokens") or 0)
    ops = int(lt.get("artifact_operations") or 0)
    ret = int(lt.get("artifact_retained") or 0)
    rew = round((1 - ret / ops) * 100) if ops else 0
    exp = round((100 - rew) * 0.65) if ops else 0
    evo = max(0, 100 - rew - exp) if ops else 0
    span = data.get("span") or {}
    first_date = (span.get("first") or {}).get("date")
    last_date = (span.get("last") or {}).get("date")
    repo = {
        "id": "repo",
        "name": name,
        "maintenance": {"first_commit_at": first_date, "last_commit_at": last_date, "span_days": 1 if first_date else 0, "active_days": int(lt.get("commits") or 0)},
        "code": {"loc": 0, "files": 0, "insertions": 0, "deletions": 0, "commits": int(data.get("commits_in_history") or lt.get("commits") or 0)},
        "effectiveness": {"score_pct": exp + evo, "expansion_pct": exp, "evolution_pct": evo, "rework_pct": rew,
                          "basis": "git+aipow" if ops else "git", "ai_pow_commits": int(lt.get("commits") or 0),
                          "rework_detail": {"git_churn_pct": 0.0, "precommit_rework_pct": float(rew) if ops else None,
                                            "overwritten_pct": None, "reintroduced_pct": None}},
        "tokens": {"total": total_tok, "by_source": [{"label": "Recorded Models", "tokens": total_tok, "share": 1.0}] if total_tok else []},
    }
    return {
        "demo": bool(data.get("demo")),
        "projects": [{
            "id": "default", "name": name, "repo_count": 1,
            "tokens": {"total": total_tok, "by_source": repo["tokens"]["by_source"],
                       "by_repo": [{"id": "repo", "name": name, "tokens": total_tok, "share": 1.0}] if total_tok else []},
            "maintenance": repo["maintenance"], "code": repo["code"],
            "effectiveness": {"score_pct": exp + evo, "expansion_pct": exp, "evolution_pct": evo, "rework_pct": rew},
            "repos": [repo],
        }],
    }


def render(data):
    """Single-commit/repo view, rendered with the streamlined v2 portfolio UI."""
    return render_portfolio(_legacy_to_portfolio(data))


def render_index(data):
    """Repository/portfolio dashboard view."""
    return render_portfolio(_legacy_to_portfolio(data))


def render_dashboard(data):
    """Multi-project dashboard view (v2 portfolio renderer)."""
    if data.get("schema") == "aipow-portfolio-v2":
        return render_portfolio(data)
    repos = []
    for item in (data.get("projects") or []):
        g = item.get("git") or {}
        lt = item.get("lifetime") or {}
        tok = int(lt.get("input_tokens") or 0) + int(lt.get("output_tokens") or 0)
        ops = int(lt.get("artifact_operations") or 0)
        ret = int(lt.get("artifact_retained") or 0)
        rew = round((1 - ret / ops) * 100) if ops else 0
        exp = max(0, 100 - rew) if ops or g.get("insertions") else 0
        repos.append({
            "id": item.get("project") or "repo",
            "name": item.get("project") or "repo",
            "maintenance": {"first_commit_at": g.get("first"), "last_commit_at": g.get("last"),
                            "span_days": max(1, int(g.get("active_days") or 0)) if g.get("first") else 0,
                            "active_days": int(g.get("active_days") or 0)},
            "code": {"loc": max(0, int(g.get("net") or 0)), "files": 0,
                     "insertions": int(g.get("insertions") or 0), "deletions": int(g.get("deletions") or 0),
                     "commits": int(g.get("commits") or 0)},
            "effectiveness": {"score_pct": exp, "expansion_pct": exp, "evolution_pct": 0, "rework_pct": rew,
                              "basis": "git+aipow" if ops else "git", "ai_pow_commits": int(lt.get("commits") or 0),
                              "rework_detail": {"git_churn_pct": 0.0, "precommit_rework_pct": float(rew) if ops else None,
                                                "overwritten_pct": None, "reintroduced_pct": None}},
            "tokens": {"total": tok, "by_source": [{"label": "Recorded Models", "tokens": tok, "share": 1.0}] if tok else []},
        })
    total_tok = sum(r["tokens"]["total"] for r in repos)
    return render_portfolio({
        "demo": bool(data.get("demo")),
        "projects": [{
            "id": "workspace", "name": "Workspace", "repo_count": len(repos),
            "tokens": {"total": total_tok,
                       "by_source": [{"label": "Recorded Models", "tokens": total_tok, "share": 1.0}] if total_tok else [],
                       "by_repo": [{"id": r["id"], "name": r["name"], "tokens": r["tokens"]["total"],
                                    "share": round(r["tokens"]["total"] / total_tok, 4)} for r in repos if r["tokens"]["total"]] if total_tok else []},
            "maintenance": {"first_commit_at": min((r["maintenance"]["first_commit_at"] for r in repos if r["maintenance"]["first_commit_at"]), default=None),
                            "last_commit_at": max((r["maintenance"]["last_commit_at"] for r in repos if r["maintenance"]["last_commit_at"]), default=None),
                            "span_days": max((r["maintenance"]["span_days"] for r in repos), default=0),
                            "active_days": max((r["maintenance"]["active_days"] for r in repos), default=0)},
            "code": {"loc": sum(r["code"]["loc"] for r in repos), "files": 0,
                     "insertions": sum(r["code"]["insertions"] for r in repos),
                     "deletions": sum(r["code"]["deletions"] for r in repos),
                     "commits": sum(r["code"]["commits"] for r in repos)},
            "effectiveness": {"score_pct": round(sum(r["effectiveness"]["score_pct"] for r in repos) / len(repos)) if repos else 0,
                              "expansion_pct": round(sum(r["effectiveness"]["expansion_pct"] for r in repos) / len(repos)) if repos else 0,
                              "evolution_pct": 0,
                              "rework_pct": round(sum(r["effectiveness"]["rework_pct"] for r in repos) / len(repos)) if repos else 0},
            "repos": repos,
        }],
    })
