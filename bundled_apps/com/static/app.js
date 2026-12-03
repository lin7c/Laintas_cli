(() => {
  const LABELS = { idle: "Idle", working: "Working", success: "Complete" };
  const state = {
    agents: [],
    terminals: [],
    sessions: [],
    currentSession: "host",
    hostConfigured: false,
    appConfigured: false,
    open: null,
    activeTerminal: null,
    editingAvatar: null,
    availableAgents: [],
    chatAgentId: "primary",
    roles: [],
    hireOptions: { roles: [], tools: [], models: [], terminals: [], home_terminal: "term0" },
    memberIds: ["primary"],
    seq: 0,
    streaming: null,
    presets: { styles: [], labels: LABELS, style_labels: {} },
  };

  const els = {
    app: document.getElementById("app"),
    stack: document.getElementById("avatar-stack"),
    cue: document.getElementById("workspace-cue-text"),
    sessionTitle: document.getElementById("session-title"),
    teamTrigger: document.getElementById("team-trigger"),
    sessionTrigger: document.getElementById("session-trigger"),
    workspaceTrigger: document.getElementById("workspace-trigger"),
    overlay: document.getElementById("overlay-layer"),
    teamPanel: document.getElementById("team-panel"),
    sessionPanel: document.getElementById("session-panel"),
    workspacePanel: document.getElementById("workspace-panel"),
    teamList: document.getElementById("team-list"),
    sessionList: document.getElementById("session-list"),
    sessionNew: document.getElementById("session-new"),
    sessionUser: document.getElementById("session-user"),
    sessionMembers: document.getElementById("session-members"),
    sessionMembersToggle: document.getElementById("session-members-toggle"),
    sessionMembersSummary: document.getElementById("session-members-summary"),
    hireOpen: document.getElementById("hire-open"),
    hireForm: document.getElementById("hire-form"),
    hireName: document.getElementById("hire-name"),
    hireProfile: document.getElementById("hire-profile"),
    hireProfileDesc: document.getElementById("hire-profile-desc"),
    hireToolsPresetLabel: document.getElementById("hire-tools-preset-label"),
    hireToolPicker: document.getElementById("hire-tool-picker"),
    hirePrompt: document.getElementById("hire-prompt"),
    hireModel: document.getElementById("hire-model"),
    hireModelHint: document.getElementById("hire-model-hint"),
    hireTerminal: document.getElementById("hire-terminal"),
    hireCancel: document.getElementById("hire-cancel"),
    termOpen: document.getElementById("term-open"),
    termForm: document.getElementById("term-form"),
    termName: document.getElementById("term-name"),
    termCancel: document.getElementById("term-cancel"),
    termTabs: document.getElementById("term-tabs"),
    termOutput: document.getElementById("term-output"),
    termMeta: document.getElementById("term-meta"),
    thread: document.getElementById("thread"),
    form: document.getElementById("composer"),
    input: document.getElementById("composer-input"),
  };

  const panels = {
    team: els.teamPanel,
    session: els.sessionPanel,
    workspace: els.workspacePanel,
  };
  const triggers = {
    team: els.teamTrigger,
    session: els.sessionTrigger,
    workspace: els.workspaceTrigger,
  };

  const json = async (url, options) => {
    const response = await fetch(url, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.error || response.statusText || "request failed");
      error.status = response.status;
      error.body = data;
      throw error;
    }
    return data;
  };

  const avatarUrl = (agent, presentation) => {
    const binding = agent && agent.avatar;
    const style = (binding && binding.style) || "char-1";
    const key = presentation || "idle";
    const mapped = (binding && binding.states && binding.states[key]) || `preset:${style}/${key}`;
    if (String(mapped).startsWith("preset:")) {
      const rest = String(mapped).slice("preset:".length);
      return `/avatars/preset/${rest}.png`;
    }
    return mapped;
  };

  const agentLabel = (agent) => (agent && (agent.name || agent.id)) || "agent";
  const agentRole = (agent) => (agent && (agent.title || agent.description)) || "";
  const workplaceOf = (agent) =>
    (agent && (agent.stationed_terminal || agent.deployment_terminal)) || "";
  const byId = (id) => state.agents.find((agent) => agent.id === id);
  const presentationOf = (agent) => (agent && agent.presentation) || "idle";
  const styleLabel = (style) => (state.presets.style_labels && state.presets.style_labels[style]) || style;
  const sessionTitleText = () => {
    if (state.currentSession === "host") return "Host";
    return state.currentSession || "Session";
  };

  function positionPanel(name) {
    const panel = panels[name];
    const trigger = triggers[name];
    if (!panel || !trigger || panel.hidden) return;
    const appBox = els.app.getBoundingClientRect();
    const trig = trigger.getBoundingClientRect();
    const bar = document.querySelector(".topbar");
    const barBox = bar ? bar.getBoundingClientRect() : trig;
    const gap = 8;
    const pad = 16;
    const width = panel.offsetWidth || Math.min(400, appBox.width - pad * 2);
    const triggerCenter = (trig.left + trig.right) / 2;
    const appCenter = (appBox.left + appBox.right) / 2;
    let left = triggerCenter >= appCenter
      ? trig.right - appBox.left - width
      : trig.left - appBox.left;
    const maxLeft = appBox.width - width - pad;
    left = Math.max(pad, Math.min(left, Math.max(pad, maxLeft)));
    // Hang below the whole header so stacked controls in the topbar
    // stay visible and clickable (session title sits above the workspace cue).
    const top = barBox.bottom - appBox.top + gap;
    panel.style.top = `${Math.round(top)}px`;
    panel.style.left = `${Math.round(left)}px`;
  }

  function setOpen(name) {
    const next = name || null;
    const prev = state.open;
    state.open = next;
    const any = Boolean(state.open);
    if (any) els.overlay.hidden = false;
    Object.entries(panels).forEach(([key, node]) => {
      const shouldOpen = state.open === key;
      if (shouldOpen) {
        node.hidden = false;
        requestAnimationFrame(() => {
          positionPanel(key);
          node.classList.add("is-open");
        });
      } else if (node.classList.contains("is-open") || (prev === key && !node.hidden)) {
        node.classList.remove("is-open");
        window.setTimeout(() => {
          if (state.open !== key) node.hidden = true;
          if (!state.open) els.overlay.hidden = true;
        }, 200);
      } else {
        node.hidden = true;
      }
    });
    if (!any && !(prev && panels[prev])) els.overlay.hidden = true;
    Object.entries(triggers).forEach(([key, node]) => {
      node.setAttribute("aria-expanded", String(state.open === key));
    });
    if (state.open !== "team") {
      setHiringMode(false);
      if (els.hireForm) els.hireForm.hidden = true;
    }
    if (state.open === "workspace") refreshSnapshot();
    if (state.open === "session") loadSessions().then(renderSessions).catch(() => renderSessions());
    if (state.open) requestAnimationFrame(() => positionPanel(state.open));
  }

  function setAvatarSrc(img, url, presentation) {
    if (!img) return;
    const current = img.getAttribute("src") || "";
    if (presentation) {
      const wrap = img.closest(".av, .msg-av, .team-card, .member-card");
      if (wrap) wrap.dataset.presentation = presentation;
    }
    if (current === url) return;
    img.classList.add("is-swapping");
    window.setTimeout(() => {
      img.src = url;
      img.classList.remove("is-swapping");
    }, 80);
  }

  function refreshThreadAvatars() {
    document.querySelectorAll(".msg-av img[data-agent-id]").forEach((img) => {
      const agent = byId(img.getAttribute("data-agent-id"));
      if (agent) setAvatarSrc(img, avatarUrl(agent, presentationOf(agent)), presentationOf(agent));
    });
  }

  function renderHeader() {
    const participants = state.agents.slice(0, 4);
    els.stack.innerHTML = "";
    participants.forEach((agent) => {
      const wrap = document.createElement("span");
      wrap.className = "av";
      const img = document.createElement("img");
      img.alt = agentLabel(agent);
      img.src = avatarUrl(agent, presentationOf(agent));
      wrap.dataset.presentation = presentationOf(agent);
      wrap.appendChild(img);
      els.stack.appendChild(wrap);
    });
    els.sessionTitle.textContent = sessionTitleText();

    const working = state.agents.filter((agent) => presentationOf(agent) === "working");
    if (working.length) {
      const lead = working[0];
      const place = workplaceOf(lead);
      els.cue.textContent = place
        ? `${agentLabel(lead)} is working in ${place}`
        : `${agentLabel(lead)} is working`;
    } else {
      const done = state.agents.find((agent) => presentationOf(agent) === "success");
      els.cue.textContent = done
        ? `${agentLabel(done)} just finished`
        : "Everyone is idle";
    }
  }

  function renderPortraitPicks(agent, mount) {
    const styles = state.presets.styles || [];
    const current = (agent.avatar && agent.avatar.style) || "char-1";
    mount.innerHTML = "";
    mount.className = "style-picks";
    styles.forEach((style) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "portrait-pick";
      button.title = styleLabel(style);
      button.setAttribute("aria-label", styleLabel(style));
      button.setAttribute("aria-pressed", String(style === current));
      const img = document.createElement("img");
      img.alt = "";
      img.src = `/avatars/preset/${style}/idle.png`;
      button.appendChild(img);
      button.addEventListener("click", async (event) => {
        event.stopPropagation();
        try {
          await json("/api/avatars/assign", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ agent_id: agent.id, style }),
          });
          await loadRoster();
          renderHeader();
          renderTeam();
          if (state.open) positionPanel(state.open);
        } catch (error) {
          appendSystem(error.message);
        }
      });
      mount.appendChild(button);
    });
  }

  function renderTeam() {
    els.teamList.innerHTML = "";
    if (!state.agents.length) {
      const li = document.createElement("li");
      li.className = "team-card";
      li.innerHTML = `<div class="role"></div>`;
      li.querySelector(".role").textContent = state.hostConfigured
        ? "No agents are visible in this session."
        : "The parent team is not connected. Restart com from the parent CLI so the host bridge can publish the existing roster.";
      els.teamList.appendChild(li);
      return;
    }
    state.agents.forEach((agent) => {
      const li = document.createElement("li");
      const status = presentationOf(agent);
      const place = workplaceOf(agent);
      const role = agentRole(agent);
      const editing = state.editingAvatar === agent.id;
      li.className = "team-card" + (status === "working" ? " active" : "");
      li.innerHTML = `
        <div class="team-main">
          <button type="button" class="portrait" aria-label="Change portrait for ${escapeText(agentLabel(agent))}">
            <img alt="" src="${avatarUrl(agent, status)}">
          </button>
          <div class="team-copy">
            <div class="name"></div>
            <div class="role"></div>
            <button type="button" class="portrait-toggle"></button>
          </div>
          <span class="badge ${status}"></span>
        </div>
        <div class="avatar-editor" ${editing ? "" : "hidden"}></div>`;
      li.querySelector(".name").textContent = agentLabel(agent);
      const subtitle = [role, place ? `Stationed in ${place}` : ""]
        .filter(Boolean)
        .join(" · ");
      li.querySelector(".role").textContent = subtitle || "No workplace assigned";
      li.querySelector(".badge").textContent = LABELS[status] || status;
      const toggle = li.querySelector(".portrait-toggle");
      toggle.textContent = editing ? "Hide portraits" : "Change portrait";
      const editor = li.querySelector(".avatar-editor");
      if (editing) renderPortraitPicks(agent, editor);
      const openEditor = (event) => {
        event.stopPropagation();
        state.editingAvatar = editing ? null : agent.id;
        renderTeam();
        if (state.open) positionPanel(state.open);
      };
      toggle.addEventListener("click", openEditor);
      li.querySelector(".portrait").addEventListener("click", openEditor);
      li.querySelector(".team-copy").addEventListener("click", (event) => {
        if (event.target.closest(".portrait-toggle")) return;
        if (place) {
          state.activeTerminal = place;
          setOpen("workspace");
          renderWorkspace();
        }
      });
      els.teamList.appendChild(li);
    });
  }

  function renderSessions() {
    els.sessionList.innerHTML = "";
    (state.sessions || []).forEach((session) => {
      const li = document.createElement("li");
      li.className = "session-card" + (session.current ? " current" : "");
      li.innerHTML = `
        <div>
          <div class="name"></div>
          <div class="role"></div>
        </div>
        <div class="session-actions"></div>`;
      li.querySelector(".name").textContent = session.title || session.id;
      li.querySelector(".role").textContent = session.description || "";
      const actions = li.querySelector(".session-actions");
      if (!session.current) {
        const use = document.createElement("button");
        use.type = "button";
        use.className = "primary";
        use.textContent = "Switch";
        use.addEventListener("click", () => switchSession(session.id));
        actions.appendChild(use);
      }
      if (session.closeable) {
        const close = document.createElement("button");
        close.type = "button";
        close.textContent = "Close";
        close.addEventListener("click", () => closeSession(session.id));
        actions.appendChild(close);
      }
      els.sessionList.appendChild(li);
    });
    if (state.open === "session") positionPanel("session");
  }

  function workplaceOwner(term) {
    return byId(term.stationed_agent_id) || state.agents.find((agent) => workplaceOf(agent) === term.name);
  }

  function renderWorkspace() {
    const terminals = state.terminals.slice();
    if (!state.activeTerminal && terminals.length) {
      const busy = terminals.find((term) => {
        const owner = workplaceOwner(term);
        return owner && presentationOf(owner) === "working";
      });
      const term0 = terminals.find((term) => term.name === "term0");
      state.activeTerminal = (busy || term0 || terminals[0]).name;
    }
    els.termTabs.innerHTML = "";
    terminals.forEach((term) => {
      const owner = workplaceOwner(term);
      const status = owner ? presentationOf(owner) : "idle";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "term-tab";
      button.setAttribute("aria-selected", String(term.name === state.activeTerminal));
      button.innerHTML = `<span></span><span class="badge ${status}"></span>`;
      button.querySelector("span").textContent = term.name;
      button.querySelector(".badge").textContent = LABELS[status] || status;
      button.addEventListener("click", () => {
        state.activeTerminal = term.name;
        renderWorkspace();
        refreshSnapshot();
      });
      els.termTabs.appendChild(button);
    });
    if (!terminals.length) {
      els.termOutput.textContent = "No terminals are visible in this session.";
      els.termMeta.textContent = "";
      return;
    }
    const current = terminals.find((term) => term.name === state.activeTerminal) || terminals[0];
    const owner = workplaceOwner(current);
    const cwd = current.last_cwd || "the current project folder";
    els.termMeta.innerHTML = `<span>CWD: ${escapeText(cwd)}</span><span>Owner: ${escapeText(owner ? agentLabel(owner) : "Unassigned")}</span>`;
    if (state.open === "workspace") positionPanel("workspace");
  }

  function escapeText(value) {
    return String(value || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function stripTrailingDone(value) {
    return String(value || "")
      .replace(/\n(?:done|complete|finished|ok)\s*$/i, "")
      .replace(/^(?:done|complete|finished|ok)\s*$/i, "")
      .trimEnd();
  }

  function isGenericStatus(value) {
    return /^(?:done|complete|finished|ok|success)$/i.test(String(value || "").trim());
  }

  function inlineMarkdown(escaped) {
    return escaped
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[\s(])\*([^*]+)\*(?=$|[\s).,!?])/g, "$1<em>$2</em>")
      .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  }

  function renderMarkdown(source) {
    const text = stripTrailingDone(source);
    if (!text) return "";
    const blocks = [];
    const parts = text.split(/(```[\w-]*\n[\s\S]*?```)/);
    parts.forEach((part) => {
      const fence = part.match(/^```([\w-]*)\n([\s\S]*?)```$/);
      if (fence) {
        blocks.push(`<pre><code>${escapeText(fence[2].replace(/\n$/, ""))}</code></pre>`);
        return;
      }
      const chunks = part.split(/\n{2,}/);
      chunks.forEach((chunk) => {
        const lines = chunk.split("\n");
        const list = lines.length && lines.every((line) => /^\s*(?:[-*] |\d+\. )/.test(line));
        if (list) {
          const ordered = /^\s*\d+\. /.test(lines[0]);
          const items = lines.map((line) => `<li>${inlineMarkdown(escapeText(line.replace(/^\s*(?:[-*] |\d+\. )/, "")))}</li>`).join("");
          blocks.push(ordered ? `<ol>${items}</ol>` : `<ul>${items}</ul>`);
          return;
        }
        const html = inlineMarkdown(escapeText(chunk)).replace(/\n/g, "<br>");
        if (html.trim()) blocks.push(`<p>${html}</p>`);
      });
    });
    return blocks.join("");
  }

  function fillBubble(bubble, text, { markdown = true } = {}) {
    const cleaned = stripTrailingDone(text);
    bubble.dataset.raw = cleaned;
    if (markdown) {
      bubble.classList.add("md");
      bubble.innerHTML = renderMarkdown(cleaned);
    } else {
      bubble.classList.remove("md");
      bubble.textContent = cleaned;
    }
  }

  function attachActions(row) {
    if (row.querySelector(".msg-actions")) return;
    const tools = document.createElement("div");
    tools.className = "msg-actions";
    const copy = document.createElement("button");
    copy.type = "button";
    copy.textContent = "Copy";
    copy.addEventListener("click", async (event) => {
      event.stopPropagation();
      const bubble = row.querySelector(".bubble");
      const raw = (bubble && (bubble.dataset.raw || bubble.innerText || bubble.textContent)) || "";
      try {
        await navigator.clipboard.writeText(raw);
        copy.textContent = "Copied";
        window.setTimeout(() => { copy.textContent = "Copy"; }, 1200);
      } catch (_) {
        copy.textContent = "Copy failed";
        window.setTimeout(() => { copy.textContent = "Copy"; }, 1200);
      }
    });
    tools.appendChild(copy);
    (row.querySelector(".msg-body") || row).appendChild(tools);
  }

  function snapshotText(data) {
    if (!data) return "";
    if (typeof data.output === "string") return data.output;
    if (typeof data.data === "string") return data.data;
    if (data.data && typeof data.data === "object") {
      return data.data.output || data.data.text || JSON.stringify(data.data, null, 2);
    }
    return "";
  }

  async function refreshSnapshot() {
    const name = state.activeTerminal;
    if (!name || state.open !== "workspace") return;
    els.termOutput.textContent = "Reading workplace output…";
    try {
      const data = await json(`/api/terminals/${encodeURIComponent(name)}/snapshot`);
      const text = snapshotText(data);
      els.termOutput.textContent = text.trim() || "(no recent output)";
    } catch (error) {
      els.termOutput.textContent = error.message || "Could not read this workplace.";
    }
    positionPanel("workspace");
  }

  function ensureEmptyState() {
    if (els.thread.children.length) return;
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.id = "empty-state";
    if (state.currentSession === "host") {
      empty.textContent = "This is the host team session. Message the parent CLI team to assign work.";
    } else if (state.agents.length === 1) {
      empty.textContent = `This session includes only ${state.agents[0].name || state.agents[0].id}.`;
    } else {
      empty.textContent = `This is a team session for ${state.currentSession}.`;
    }
    els.thread.appendChild(empty);
  }

  function clearEmpty() {
    const empty = document.getElementById("empty-state");
    if (empty) empty.remove();
  }

  function clearThread() {
    els.thread.innerHTML = "";
    state.streaming = null;
    state.seq = 0;
  }

  function appendMessage({ role, name, agent, text, time, pending, id, kind, failed }) {
    clearEmpty();
    const row = document.createElement("div");
    row.className = "msg " + (role === "user" ? "user" : "agent");
    if (pending) row.className += " pending";
    if (failed || kind === "turn_failed") row.className += " is-failed";
    if (id) row.dataset.id = id;
    const when = time || new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    if (role === "user") {
      row.innerHTML = `<div class="msg-body"><div class="bubble"></div></div>`;
      fillBubble(row.querySelector(".bubble"), text, { markdown: false });
    } else {
      const src = agent ? avatarUrl(agent, presentationOf(agent)) : "/avatars/preset/char-1/idle.png";
      row.innerHTML = `
        <div class="msg-av"><img alt="" src="${src}" data-agent-id="${escapeText((agent && (agent.id || agent.name)) || "")}"></div>
        <div class="msg-body">
          <div class="meta"><strong></strong><span></span></div>
          <div class="bubble"></div>
        </div>`;
      row.querySelector("strong").textContent = name || agentLabel(agent);
      row.querySelector(".meta span").textContent = when;
      fillBubble(row.querySelector(".bubble"), text, { markdown: true });
    }
    attachActions(row);
    els.thread.appendChild(row);
    els.thread.parentElement.scrollTop = els.thread.parentElement.scrollHeight;
    return row;
  }

  function appendSystem(text) {
    if (!text || isGenericStatus(text)) return;
    clearEmpty();
    const row = document.createElement("div");
    row.className = "msg system";
    row.innerHTML = `<div class="bubble"></div>`;
    fillBubble(row.querySelector(".bubble"), text, { markdown: false });
    els.thread.appendChild(row);
  }

  function primaryAgent() {
    return state.agents.find((agent) => agent.role === "primary" || agent.id === "primary") || state.agents[0];
  }

  async function loadRoster() {
    const roster = await json("/api/roster");
    state.agents = roster.agents || [];
    state.terminals = roster.terminals || [];
    if (roster.presets) state.presets = roster.presets;
    if (roster.session) state.currentSession = roster.session;
    if (roster.chat_agent_id) state.chatAgentId = roster.chat_agent_id;
  }

  async function loadSessions() {
    const data = await json("/api/sessions");
    state.sessions = data.sessions || [];
    state.currentSession = data.current || state.currentSession;
    state.hostConfigured = Boolean(data.host_configured);
    state.appConfigured = Boolean(data.app_configured);
    if (Array.isArray(data.available_agents)) state.availableAgents = data.available_agents;
    renderMemberPicks();
    return data;
  }

  function selectedMemberIds() {
    if (state.memberIds && state.memberIds.length) return state.memberIds.slice();
    return ["primary"];
  }

  function updateMemberSummary() {
    const ids = selectedMemberIds();
    if (els.sessionMembersSummary) {
      els.sessionMembersSummary.textContent = ids.length === 1 && ids[0] === "primary"
        ? "Includes primary only"
        : `Includes ${ids.join(", ")}`;
    }
    if (els.sessionMembersToggle) {
      els.sessionMembersToggle.textContent = els.sessionMembers && !els.sessionMembers.hidden
        ? "Hide teammates"
        : "Add teammates";
    }
  }

  function renderMemberPicks() {
    if (!els.sessionMembers) return;
    const agents = state.availableAgents.length ? state.availableAgents : state.agents;
    const selected = new Set(selectedMemberIds());
    els.sessionMembers.innerHTML = "";
    agents.forEach((agent) => {
      const id = agent.id || agent.name;
      if (!id) return;
      const button = document.createElement("button");
      button.type = "button";
      button.className = "member-card" + (selected.has(id) ? " is-selected" : "");
      button.dataset.id = id;
      const full = byId(id) || agent;
      const img = document.createElement("img");
      img.alt = "";
      img.src = avatarUrl(full, presentationOf(full) || "idle");
      button.appendChild(img);
      const meta = document.createElement("span");
      meta.className = "meta";
      meta.innerHTML = "<strong></strong><span></span>";
      meta.querySelector("strong").textContent = id;
      meta.querySelector("span").textContent = agentRole(full) || "Teammate";
      button.appendChild(meta);
      button.addEventListener("click", () => {
        const current = new Set(selectedMemberIds());
        if (current.has(id)) {
          if (current.size === 1) return;
          current.delete(id);
        } else {
          current.add(id);
        }
        state.memberIds = Array.from(current);
        renderMemberPicks();
      });
      els.sessionMembers.appendChild(button);
    });
    updateMemberSummary();
  }

  async function loadTranscript() {
    try {
      const data = await json("/api/transcript");
      const items = (data && (data.messages || data.items || data.transcript)) || [];
      items.forEach((item) => {
        if (!item || !item.content) return;
        const role = item.role === "user" ? "user" : "agent";
        const agent = role === "agent" ? primaryAgent() : null;
        appendMessage({
          role,
          name: role === "agent" ? agentLabel(agent || { name: "primary" }) : "You",
          agent,
          text: item.content,
          kind: item.kind,
          failed: item.kind === "turn_failed",
        });
      });
    } catch (_) {
      // A missing transcript is fine on first boot.
    }
    ensureEmptyState();
  }

  async function switchSession(id) {
    try {
      await json("/api/sessions/switch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      });
      clearThread();
      state.activeTerminal = null;
      await loadSessions();
      await loadRoster();
      renderAll();
      await loadTranscript();
    } catch (error) {
      appendSystem(error.message || "Could not switch session.");
    }
  }

  async function closeSession(id) {
    try {
      await json("/api/sessions/close", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      });
      const stayed = state.currentSession === id;
      await loadSessions();
      if (stayed || state.currentSession === "host") {
        clearThread();
        state.activeTerminal = null;
        await loadRoster();
        renderAll();
        await loadTranscript();
      } else {
        renderSessions();
        renderHeader();
      }
    } catch (error) {
      appendSystem(error.message || "Could not close that session.");
    }
  }

  async function reloadTranscriptSoft() {
    const seq = state.seq;
    els.thread.innerHTML = "";
    state.streaming = null;
    await loadTranscript();
    state.seq = seq;
  }

  function handleEvents(events) {
    let finished = false;
    (events || []).forEach((event) => {
      const type = event.type;
      if (type === "ai_stream") {
        if (!state.streaming) {
          const agent = primaryAgent();
          state.streaming = appendMessage({
            role: "agent",
            name: agentLabel(agent || { name: "primary" }),
            agent,
            text: "",
            id: event.reqId,
          });
        }
        const bubble = state.streaming.querySelector(".bubble");
        const next = (bubble.dataset.raw || "") + (event.content || "");
        fillBubble(bubble, next, { markdown: true });
        els.thread.parentElement.scrollTop = els.thread.parentElement.scrollHeight;
      } else if (type === "ai_end") {
        if (state.streaming) {
          const bubble = state.streaming.querySelector(".bubble");
          fillBubble(bubble, bubble.dataset.raw || bubble.textContent || "", { markdown: true });
        }
        state.streaming = null;
      } else if (type === "final") {
        const meta = event.meta || {};
        const text = stripTrailingDone(meta.summary || event.content || "");
        if (state.streaming) {
          const bubble = state.streaming.querySelector(".bubble");
          if (text && !isGenericStatus(text) && !(bubble.dataset.raw || "").trim()) {
            fillBubble(bubble, text, { markdown: true });
          } else {
            fillBubble(bubble, bubble.dataset.raw || bubble.textContent || "", { markdown: true });
          }
          state.streaming = null;
        } else if (text && !isGenericStatus(text) && meta.status === "success") {
          const already = Array.from(els.thread.querySelectorAll(".bubble")).some((node) => (node.dataset.raw || node.textContent) === text);
          if (!already) {
            const agent = primaryAgent();
            appendMessage({
              role: "agent",
              name: agentLabel(agent || { name: "primary" }),
              agent,
              text,
            });
          }
        }
        finished = true;
      }
    });
    if (finished) reloadTranscriptSoft().catch(() => {});
  }

  async function poll() {
    try {
      const data = await json(`/api/updates?since=${state.seq}`);
      if (typeof data.seq === "number") state.seq = data.seq;
      handleEvents(data.events || []);
    } catch (_) {
      // Keep the UI usable if the bridge is briefly down.
    }
    try {
      await loadRoster();
      renderHeader();
      if (state.open === "team") renderTeam();
      if (state.open === "workspace") renderWorkspace();
      if (state.open) positionPanel(state.open);
      refreshThreadAvatars();
    } catch (_) {}
  }

  function pollDelay() {
    const busy = state.agents.some((agent) => presentationOf(agent) === "working");
    return busy ? 250 : 1200;
  }

  function schedulePoll() {
    window.setTimeout(async () => {
      await poll();
      schedulePoll();
    }, pollDelay());
  }

  function renderAll() {
    renderHeader();
    renderTeam();
    renderSessions();
    renderWorkspace();
  }

  Object.entries(triggers).forEach(([name, node]) => {
    node.addEventListener("click", (event) => {
      event.stopPropagation();
      setOpen(state.open === name ? null : name);
      if (state.open === "team") renderTeam();
      if (state.open === "workspace") renderWorkspace();
      if (state.open === "session") renderSessions();
    });
  });
  document.querySelectorAll(".close-panel").forEach((button) => {
    button.addEventListener("click", () => setOpen(null));
  });
  document.addEventListener("click", (event) => {
    if (!state.open) return;
    const panel = panels[state.open];
    if (panel && panel.contains(event.target)) return;
    if (Object.values(triggers).some((node) => node.contains(event.target))) return;
    setOpen(null);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") setOpen(null);
  });
  window.addEventListener("resize", () => {
    if (state.open) positionPanel(state.open);
  });


  if (els.sessionMembersToggle) {
    els.sessionMembersToggle.addEventListener("click", (event) => {
      event.preventDefault();
      const open = els.sessionMembers.hidden;
      els.sessionMembers.hidden = !open;
      els.sessionMembersToggle.setAttribute("aria-expanded", String(open));
      if (open) renderMemberPicks();
      else updateMemberSummary();
      if (state.open === "session") positionPanel("session");
    });
  }

  function selectedHireRole() {
    const id = els.hireProfile ? els.hireProfile.value : "";
    return (state.hireOptions.roles || []).find((role) => (role.id || "") === id)
      || { id: "", title: "General Agent", description: "General-purpose autonomous employee", allowed_tools: [], tool_mode_default: "snapshot" };
  }

  function hireToolMode() {
    const selected = document.querySelector('input[name="hire-tools"]:checked');
    return (selected && selected.value) || "preset";
  }

  function updateHireProfileSummary() {
    const role = selectedHireRole();
    const allTools = state.hireOptions.tools || [];
    if (els.hireProfileDesc) {
      els.hireProfileDesc.textContent = role.description
        || (role.id ? "" : "General-purpose autonomous employee.");
    }
    if (els.hireToolsPresetLabel) {
      if (role.id && (role.allowed_tools || []).length) {
        const n = role.allowed_tools.length;
        els.hireToolsPresetLabel.textContent = `Use this profile’s ${n} tool${n === 1 ? "" : "s"} (${role.allowed_tools.slice(0, 4).join(", ")}${n > 4 ? "…" : ""})`;
      } else {
        const n = allTools.length;
        els.hireToolsPresetLabel.textContent = n
          ? `Snapshot current tools at hire (${n} tools, frozen)`
          : "Snapshot current tools at hire";
      }
    }
  }

  function renderHireToolPicker() {
    if (!els.hireToolPicker) return;
    const role = selectedHireRole();
    const selected = new Set(role.allowed_tools && role.allowed_tools.length
      ? role.allowed_tools
      : (state.hireOptions.tools || []).map((tool) => tool.name));
    const groups = new Map();
    (state.hireOptions.tools || []).forEach((tool) => {
      const group = tool.group || "core";
      if (!groups.has(group)) groups.set(group, []);
      groups.get(group).push(tool);
    });
    const ordered = [...groups.entries()].sort((left, right) => {
      const leftSel = anySelected(left[1], selected);
      const rightSel = anySelected(right[1], selected);
      if (leftSel !== rightSel) return leftSel ? -1 : 1;
      return 0;
    });
    els.hireToolPicker.innerHTML = "";
    const meta = document.createElement("div");
    meta.className = "tool-picker-meta";
    els.hireToolPicker.appendChild(meta);
    const updateMeta = () => {
      const boxes = els.hireToolPicker.querySelectorAll('input[type="checkbox"]');
      const n = Array.from(boxes).filter((box) => box.checked).length;
      meta.textContent = `${n} of ${boxes.length} tools selected`;
    };
    ordered.forEach(([group, items]) => {
      const wrap = document.createElement("div");
      wrap.className = "tool-group";
      const head = document.createElement("div");
      head.className = "tool-group-head";
      const title = document.createElement("strong");
      title.textContent = group;
      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.textContent = "All";
      toggle.addEventListener("click", () => {
        const boxes = wrap.querySelectorAll('input[type="checkbox"]');
        const allOn = Array.from(boxes).every((box) => box.checked);
        boxes.forEach((box) => { box.checked = !allOn; });
        updateMeta();
      });
      head.append(title, toggle);
      wrap.appendChild(head);
      items.forEach((tool) => {
        const label = document.createElement("label");
        label.className = "tool-item";
        label.title = tool.description || tool.name;
        const box = document.createElement("input");
        box.type = "checkbox";
        box.value = tool.name;
        box.checked = selected.has(tool.name);
        box.addEventListener("change", updateMeta);
        const span = document.createElement("span");
        span.textContent = tool.name;
        label.append(box, span);
        wrap.appendChild(label);
      });
      els.hireToolPicker.appendChild(wrap);
    });
    updateMeta();
  }

  function anySelected(items, selected) {
    return items.some((tool) => selected.has(tool.name));
  }

  function setHiringMode(on) {
    if (!els.teamPanel) return;
    els.teamPanel.classList.toggle("is-hiring", Boolean(on));
    const heading = els.teamPanel.querySelector(".panel-head h2");
    if (heading) heading.textContent = on ? "Hire teammate" : "Team";
  }

  function syncHireToolPicker() {
    const choose = hireToolMode() === "choose";
    if (els.hireToolPicker) {
      els.hireToolPicker.hidden = !choose;
      if (choose && !els.hireToolPicker.childElementCount) renderHireToolPicker();
    }
    if (els.teamPanel) positionPanel("team");
  }

  function syncHireTerminal() {
    const deploy = document.querySelector('input[name="hire-deploy"]:checked');
    const useTerminal = deploy && deploy.value === "terminal";
    if (els.hireTerminal) {
      els.hireTerminal.disabled = !useTerminal;
      els.hireTerminal.hidden = !useTerminal;
    }
  }

  function resetHireForm() {
    if (els.hireName) els.hireName.value = "";
    if (els.hireProfile) els.hireProfile.value = "";
    if (els.hirePrompt) els.hirePrompt.value = "";
    if (els.hireModel) els.hireModel.value = "";
    const preset = document.querySelector('input[name="hire-tools"][value="preset"]');
    if (preset) preset.checked = true;
    const undeployed = document.querySelector('input[name="hire-deploy"][value="none"]');
    if (undeployed) undeployed.checked = true;
    if (els.hireTerminal) els.hireTerminal.value = "";
    updateHireProfileSummary();
    renderHireToolPicker();
    syncHireToolPicker();
    syncHireTerminal();
  }

  async function loadHireOptions() {
    try {
      const data = await json("/api/hire-options");
      state.hireOptions = data || state.hireOptions;
      state.roles = (data.roles || []).filter((role) => role.id);
    } catch (_) {
      state.roles = state.roles || [];
    }
    if (els.hireProfile) {
      const current = els.hireProfile.value;
      els.hireProfile.innerHTML = "";
      (state.hireOptions.roles || []).forEach((role) => {
        const option = document.createElement("option");
        option.value = role.id || "";
        option.textContent = role.title || role.name || "General Agent";
        els.hireProfile.appendChild(option);
      });
      if ([...els.hireProfile.options].some((option) => option.value === current)) {
        els.hireProfile.value = current;
      }
    }
    if (els.hireModel) {
      const current = els.hireModel.value;
      els.hireModel.innerHTML = "";
      const def = document.createElement("option");
      def.value = "";
      def.textContent = "Backend default";
      els.hireModel.appendChild(def);
      (state.hireOptions.models || []).forEach((model) => {
        const option = document.createElement("option");
        option.value = model.id;
        option.textContent = model.provider ? `${model.id} (${model.provider})` : model.id;
        els.hireModel.appendChild(option);
      });
      if ([...els.hireModel.options].some((option) => option.value === current)) {
        els.hireModel.value = current;
      }
      if (els.hireModelHint) {
        els.hireModelHint.textContent = (state.hireOptions.models || []).length
          ? "Uses the parent CLI’s current backend default unless you pin a model."
          : "Model catalog is unavailable; the hire will use the backend default.";
      }
    }
    if (els.hireTerminal) {
      const current = els.hireTerminal.value;
      els.hireTerminal.innerHTML = "";
      const placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = "Select a terminal";
      els.hireTerminal.appendChild(placeholder);
      const home = state.hireOptions.home_terminal || "term0";
      (state.hireOptions.terminals || []).forEach((term) => {
        const option = document.createElement("option");
        option.value = term.name;
        const bits = [term.name];
        if (term.name === home) bits.push("home");
        if (!term.alive) bits.push("not live");
        if (term.stationed_agent_id) bits.push(`occupied by ${term.stationed_agent_id}`);
        option.textContent = bits.join(" · ");
        option.disabled = !term.available;
        els.hireTerminal.appendChild(option);
      });
      if ([...els.hireTerminal.options].some((option) => option.value === current && !option.disabled)) {
        els.hireTerminal.value = current;
      }
    }
    updateHireProfileSummary();
    renderHireToolPicker();
    syncHireToolPicker();
    syncHireTerminal();
  }

  function toggleForm(form, open) {
    if (!form) return;
    form.hidden = !open;
    if (open) {
      const first = form.querySelector("input, select");
      if (first) first.focus();
    }
    if (state.open) positionPanel(state.open);
  }

  if (els.hireOpen) els.hireOpen.addEventListener("click", () => {
    resetHireForm();
    setHiringMode(true);
    toggleForm(els.hireForm, true);
  });
  if (els.hireCancel) els.hireCancel.addEventListener("click", () => {
    setHiringMode(false);
    toggleForm(els.hireForm, false);
  });
  if (els.hireProfile) {
    els.hireProfile.addEventListener("change", () => {
      updateHireProfileSummary();
      renderHireToolPicker();
      if (hireToolMode() === "choose") syncHireToolPicker();
      if (state.open === "team") positionPanel("team");
    });
  }
  document.querySelectorAll('input[name="hire-tools"]').forEach((input) => {
    input.addEventListener("change", () => {
      if (hireToolMode() === "choose") renderHireToolPicker();
      syncHireToolPicker();
    });
  });
  document.querySelectorAll('input[name="hire-deploy"]').forEach((input) => {
    input.addEventListener("change", syncHireTerminal);
  });
  if (els.termOpen) els.termOpen.addEventListener("click", () => toggleForm(els.termForm, true));
  if (els.termCancel) els.termCancel.addEventListener("click", () => toggleForm(els.termForm, false));

  if (els.hireForm) {
    els.hireForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const name = els.hireName.value.trim();
      if (!name) return;
      const mode = hireToolMode();
      let tools = "role";
      if (mode === "inherit") tools = "inherit";
      else if (mode === "choose") {
        tools = Array.from(els.hireToolPicker.querySelectorAll('input[type="checkbox"]:checked')).map((box) => box.value);
        if (!tools.length) {
          appendSystem("Choose at least one tool, or use a preset / inherit policy.");
          return;
        }
      } else {
        tools = selectedHireRole().id ? "role" : "snapshot";
      }
      const deploy = document.querySelector('input[name="hire-deploy"]:checked');
      const terminal = (deploy && deploy.value === "terminal") ? (els.hireTerminal.value || "") : "";
      if (deploy && deploy.value === "terminal" && !terminal) {
        appendSystem("Select a live, unoccupied terminal, or leave the teammate undeployed.");
        return;
      }
      try {
        await json("/api/agents", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            name,
            profile: els.hireProfile.value || "",
            prompt: (els.hirePrompt && els.hirePrompt.value) || "",
            tools,
            model: (els.hireModel && els.hireModel.value) || "",
            terminal,
          }),
        });
        resetHireForm();
        setHiringMode(false);
        toggleForm(els.hireForm, false);
        await loadRoster();
        await loadSessions();
        await loadHireOptions();
        renderAll();
      } catch (error) {
        appendSystem(error.message || "Could not hire that teammate.");
      }
    });
  }

  if (els.termForm) {
    els.termForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const name = els.termName.value.trim();
      if (!name) return;
      try {
        await json("/api/terminals", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name }),
        });
        els.termName.value = "";
        toggleForm(els.termForm, false);
        state.activeTerminal = name;
        await loadRoster();
        renderAll();
        if (state.open === "workspace") refreshSnapshot();
      } catch (error) {
        appendSystem(error.message || "Could not create that terminal.");
      }
    });
  }

  els.sessionNew.addEventListener("submit", async (event) => {
    event.preventDefault();
    const user = els.sessionUser.value.trim();
    if (!user) return;
    const agentIds = selectedMemberIds();
    if (!agentIds.length) {
      appendSystem("Choose at least one teammate for the new session.");
      return;
    }
    try {
      await json("/api/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: user, title: user, agent_ids: agentIds }),
      });
      els.sessionUser.value = "";
      state.memberIds = ["primary"];
      if (els.sessionMembers) els.sessionMembers.hidden = true;
      if (els.sessionMembersToggle) els.sessionMembersToggle.setAttribute("aria-expanded", "false");
      updateMemberSummary();
      clearThread();
      state.activeTerminal = null;
      await loadSessions();
      await loadRoster();
      renderAll();
      await loadTranscript();
    } catch (error) {
      appendSystem(error.message || "Could not open that session.");
    }
  });

  els.form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const text = els.input.value.trim();
    if (!text) return;
    els.input.value = "";
    appendMessage({ role: "user", text });
    try {
      const result = await json("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text }),
      });
      const agentId = (result && result.agent_id) || state.chatAgentId;
      const agent = byId(agentId);
      if (agent) {
        agent.status = "thinking";
        agent.busy = true;
        agent.presentation = "working";
        renderHeader();
        if (state.open === "team") renderTeam();
        refreshThreadAvatars();
      }
      await poll();
    } catch (error) {
      appendSystem(error.message || "Could not send that message.");
    }
  });

  async function start() {
    try {
      const boot = await json("/api/bootstrap");
      if (boot.presets) state.presets = boot.presets;
      if (boot.session) state.currentSession = boot.session;
      state.hostConfigured = Boolean(boot.host_bridge_configured);
      state.appConfigured = Boolean(boot.app_bridge_configured);
      if (!boot.host_bridge_configured) {
        appendSystem("The parent team is not connected. Restart com from the parent CLI to publish primary, scout, foreman, and the existing terminal tree.");
      }
    } catch (_) {}
    try {
      await loadHireOptions();
    } catch (_) {}
    try {
      await loadSessions();
    } catch (_) {}
    try {
      await loadRoster();
    } catch (error) {
      appendSystem(error.message || "Could not load the team.");
    }
    renderAll();
    await loadTranscript();
    schedulePoll();
  }

  start();
})();
