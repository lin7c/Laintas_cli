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
    state.open = name || null;
    const any = Boolean(state.open);
    els.overlay.hidden = !any;
    Object.entries(panels).forEach(([key, node]) => {
      node.hidden = state.open !== key;
    });
    Object.entries(triggers).forEach(([key, node]) => {
      node.setAttribute("aria-expanded", String(state.open === key));
    });
    if (state.open === "workspace") refreshSnapshot();
    if (state.open === "session") loadSessions().then(renderSessions).catch(() => renderSessions());
    if (state.open) {
      requestAnimationFrame(() => positionPanel(state.open));
    }
  }

  function refreshThreadAvatars() {
    document.querySelectorAll(".msg-av img[data-agent-id]").forEach((img) => {
      const agent = byId(img.getAttribute("data-agent-id"));
      if (agent) img.src = avatarUrl(agent, presentationOf(agent));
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

  function appendMessage({ role, name, agent, text, time, pending, id }) {
    clearEmpty();
    const row = document.createElement("div");
    row.className = "msg " + (role === "user" ? "user" : "agent");
    if (pending) row.className += " pending";
    if (id) row.dataset.id = id;
    const when = time || new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    if (role === "user") {
      row.innerHTML = `<div><div class="bubble"></div></div>`;
      row.querySelector(".bubble").textContent = text;
    } else {
      const src = agent ? avatarUrl(agent, presentationOf(agent)) : "/avatars/preset/char-1/idle.png";
      row.innerHTML = `
        <div class="msg-av"><img alt="" src="${src}" data-agent-id="${escapeText((agent && (agent.id || agent.name)) || "")}"></div>
        <div>
          <div class="meta"><strong></strong><span></span></div>
          <div class="bubble"></div>
        </div>`;
      row.querySelector("strong").textContent = name || agentLabel(agent);
      row.querySelector(".meta span").textContent = when;
      row.querySelector(".bubble").textContent = text;
    }
    els.thread.appendChild(row);
    els.thread.parentElement.scrollTop = els.thread.parentElement.scrollHeight;
    return row;
  }

  function appendSystem(text) {
    clearEmpty();
    const row = document.createElement("div");
    row.className = "msg system";
    row.innerHTML = `<div class="bubble"></div>`;
    row.querySelector(".bubble").textContent = text;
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

  function renderMemberPicks() {
    if (!els.sessionMembers) return;
    const agents = state.availableAgents.length ? state.availableAgents : state.agents;
    const previous = new Set(
      Array.from(els.sessionMembers.querySelectorAll("input:checked")).map((node) => node.value)
    );
    els.sessionMembers.innerHTML = "";
    agents.forEach((agent) => {
      const id = agent.id || agent.name;
      if (!id) return;
      const label = document.createElement("label");
      label.className = "member-pick";
      const box = document.createElement("input");
      box.type = "checkbox";
      box.name = "member";
      box.value = id;
      if (previous.has(id) || (!previous.size && id === "primary")) box.checked = true;
      label.appendChild(box);
      const text = document.createElement("span");
      text.textContent = id;
      label.appendChild(text);
      els.sessionMembers.appendChild(label);
    });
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

  function handleEvents(events) {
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
        state.streaming.querySelector(".bubble").textContent += event.content || "";
        els.thread.parentElement.scrollTop = els.thread.parentElement.scrollHeight;
      } else if (type === "ai_end") {
        state.streaming = null;
      } else if (type === "final") {
        const meta = event.meta || {};
        const text = (meta.summary || event.content || "").trim();
        if (state.streaming) {
          if (text && !state.streaming.querySelector(".bubble").textContent.trim()) {
            state.streaming.querySelector(".bubble").textContent = text;
          }
          state.streaming = null;
        } else if (text && meta.status && meta.status !== "success") {
          appendSystem(text);
        } else if (text) {
          const already = text && Array.from(els.thread.querySelectorAll(".bubble")).some((node) => node.textContent === text);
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
      }
    });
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

  els.sessionNew.addEventListener("submit", async (event) => {
    event.preventDefault();
    const user = els.sessionUser.value.trim();
    if (!user) return;
    const agentIds = Array.from(els.sessionMembers.querySelectorAll("input:checked")).map((node) => node.value);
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
