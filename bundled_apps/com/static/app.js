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
    seqReady: false,
    currentUserTurn: 0,
    streaming: null,
    theme: "light",
    modes: [],
    activeMode: "act",
    messages: [],
    messageUnread: 0,
    approvals: [],
    editingAgentId: null,
    lastSnapshotAt: 0,
    snapshotByName: Object.create(null),
    approvalHistory: [],
    workspaceView: "grid",
    workspaceAnimating: false,
    stickToBottom: true,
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
    editForm: document.getElementById("edit-form"),
    editName: document.getElementById("edit-name"),
    editProfile: document.getElementById("edit-profile"),
    editProfileDesc: document.getElementById("edit-profile-desc"),
    editToolsPresetLabel: document.getElementById("edit-tools-preset-label"),
    editToolPicker: document.getElementById("edit-tool-picker"),
    editPrompt: document.getElementById("edit-prompt"),
    editModel: document.getElementById("edit-model"),
    editTerminal: document.getElementById("edit-terminal"),
    editCancel: document.getElementById("edit-cancel"),
    editIdLine: document.getElementById("edit-id-line"),
    editDeployFields: document.getElementById("edit-deploy-fields"),
    settingsTrigger: document.getElementById("settings-trigger"),
    settingsPanel: document.getElementById("settings-panel"),
    settingsBadge: document.getElementById("settings-badge"),
    modeList: document.getElementById("mode-list"),
    messageList: document.getElementById("message-list"),
    messagesSeen: document.getElementById("messages-seen"),
    messagesClear: document.getElementById("messages-clear"),
    sessionEdit: document.getElementById("session-edit"),
    sessionEditMembers: document.getElementById("session-edit-members"),
    sessionEditSave: document.getElementById("session-edit-save"),
    sessionEditCancel: document.getElementById("session-edit-cancel"),
    approvalDock: document.getElementById("approval-dock"),
    termOpen: document.getElementById("term-open"),
    termForm: document.getElementById("term-form"),
    termName: document.getElementById("term-name"),
    termSshFields: document.getElementById("term-ssh-fields"),
    termSshTarget: document.getElementById("term-ssh-target"),
    termSshPort: document.getElementById("term-ssh-port"),
    termSshIdentity: document.getElementById("term-ssh-identity"),
    termSshRemoteCliWrap: document.getElementById("term-ssh-remote-cli-wrap"),
    termSshRemoteCli: document.getElementById("term-ssh-remote-cli"),
    termCancel: document.getElementById("term-cancel"),
    termBack: document.getElementById("term-back"),
    workspaceHeading: document.getElementById("workspace-heading"),
    workspaceToolbar: document.getElementById("workspace-toolbar"),
    termGrid: document.getElementById("term-grid"),
    termStage: document.getElementById("term-stage"),
    termFrame: document.getElementById("term-frame"),
    termOutput: document.getElementById("term-output"),
    termMeta: document.getElementById("term-meta"),
    termFocusHint: document.getElementById("term-focus-hint"),
    canvas: document.getElementById("canvas"),
    thread: document.getElementById("thread"),
    threadScroll: document.getElementById("thread-scroll"),
    threadScrollThumb: document.getElementById("thread-scroll-thumb"),
    jumpLatest: document.getElementById("jump-latest"),
    form: document.getElementById("composer"),
    input: document.getElementById("composer-input"),
  };

  const panels = {
    team: els.teamPanel,
    session: els.sessionPanel,
    workspace: els.workspacePanel,
    settings: els.settingsPanel,
  };
  const triggers = {
    team: els.teamTrigger,
    session: els.sessionTrigger,
    workspace: els.workspaceTrigger,
    settings: els.settingsTrigger,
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
  const talkingLabel = () => {
    const agent = byId(state.chatAgentId);
    return agent ? agentLabel(agent) : (state.chatAgentId || "the team");
  };
  const syncTalkUi = () => {
    if (!els.input) return;
    const label = talkingLabel();
    els.input.placeholder = `Message ${label}`;
    els.input.setAttribute("aria-label", `Message ${label}`);
  };
  const workTerminals = () => (state.terminals || []).filter((term) => term.kind !== "app");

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
    if (prev === "workspace" && next !== "workspace") {
      state.workspaceView = "grid";
      state.workspaceAnimating = false;
      if (els.workspacePanel) els.workspacePanel.classList.remove("is-focused");
    }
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
      if (els.editForm) els.editForm.hidden = true;
    }
    if (state.open === "workspace") refreshSnapshot();
    if (state.open === "session") loadSessions().then(() => { renderSessions(); renderSessionEditor(); }).catch(() => renderSessions());
    if (state.open === "settings") loadSettingsPanel().catch(() => {});
    if (state.open) requestAnimationFrame(() => positionPanel(state.open));
  }

  function setAvatarSrc(img, url, presentation) {
    if (!img) return;
    const current = img.getAttribute("src") || "";
    if (presentation) {
      const wrap = img.closest(".av, .msg-av, .team-card, .member-card");
      if (wrap && wrap.dataset.presentation !== presentation) {
        wrap.dataset.presentation = presentation;
      }
    }
    if (current === url) return;
    img.src = url;
  }

  function refreshThreadAvatars() {
    document.querySelectorAll(".msg-av img[data-agent-id]").forEach((img) => {
      const agent = byId(img.getAttribute("data-agent-id"));
      if (agent) setAvatarSrc(img, avatarUrl(agent, presentationOf(agent)), presentationOf(agent));
    });
  }

  function renderHeader() {
    const participants = state.agents.slice(0, 4);
    const existing = Array.from(els.stack.querySelectorAll(":scope > .av"));
    const sameOrder = existing.length === participants.length
      && existing.every((wrap, index) => wrap.dataset.agentId === String(participants[index].id || ""));
    if (!sameOrder) els.stack.innerHTML = "";
    participants.forEach((agent, index) => {
      const pres = presentationOf(agent);
      const url = avatarUrl(agent, pres);
      const label = agentLabel(agent);
      let wrap = sameOrder ? existing[index] : null;
      let img = wrap ? wrap.querySelector("img") : null;
      if (!wrap) {
        wrap = document.createElement("span");
        wrap.className = "av";
        wrap.dataset.agentId = String(agent.id || "");
        img = document.createElement("img");
        img.alt = label;
        img.src = url;
        wrap.dataset.presentation = pres;
        wrap.appendChild(img);
        els.stack.appendChild(wrap);
      } else {
        if (wrap.dataset.presentation !== pres) wrap.dataset.presentation = pres;
        if (img) {
          if (img.alt !== label) img.alt = label;
          if ((img.getAttribute("src") || "") !== url) img.src = url;
        }
      }
    });
    const nextTitle = sessionTitleText();
    if (els.sessionTitle.textContent !== nextTitle) els.sessionTitle.textContent = nextTitle;

    const working = state.agents.filter((agent) => presentationOf(agent) === "working");
    let nextCue = "Everyone is idle";
    if (working.length) {
      const lead = working[0];
      const place = workplaceOf(lead);
      nextCue = place
        ? `${agentLabel(lead)} is working in ${place}`
        : `${agentLabel(lead)} is working`;
    } else {
      const done = state.agents.find((agent) => presentationOf(agent) === "success");
      nextCue = done
        ? `${agentLabel(done)} just finished`
        : "Everyone is idle";
    }
    if (els.cue.textContent !== nextCue) els.cue.textContent = nextCue;
    syncTalkUi();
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

  async function talkTo(agentId) {
    try {
      const data = await json("/api/talk-to", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ agent_id: agentId }),
      });
      state.chatAgentId = data.chat_agent_id || agentId;
      syncTalkUi();
      renderTeam();
      if (state.open) positionPanel(state.open);
    } catch (error) {
      if (error && error.status === 404 && String(error.message || "").toLowerCase() === "not found") {
        appendSystem("This com server is out of date and does not support Talk to yet. Restart com from laintas-cli v2.4.0+.");
      } else {
        appendSystem(error.message || "Could not change who you are talking to.");
      }
    }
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
      if (agent.role !== "subagent") {
        const actions = document.createElement("div");
        actions.className = "team-actions";
        const talkBtn = document.createElement("button");
        talkBtn.type = "button";
        talkBtn.className = "text-btn talk-btn" + (state.chatAgentId === agent.id ? " is-current" : "");
        talkBtn.textContent = state.chatAgentId === agent.id ? "Talking" : "Talk to";
        talkBtn.addEventListener("click", (event) => {
          event.stopPropagation();
          talkTo(agent.id);
        });
        actions.appendChild(talkBtn);
        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.className = "text-btn";
        editBtn.textContent = "Edit settings";
        editBtn.addEventListener("click", (event) => {
          event.stopPropagation();
          openEditForm(agent.id);
        });
        actions.appendChild(editBtn);
        li.appendChild(actions);
      }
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
      if (session.current && session.kind === "members") {
        const edit = document.createElement("button");
        edit.type = "button";
        edit.textContent = "Edit teammates";
        edit.addEventListener("click", (event) => {
          event.stopPropagation();
          if (els.sessionEdit) {
            els.sessionEdit.hidden = false;
            renderSessionEditor();
            positionPanel("session");
          }
        });
        actions.appendChild(edit);
      }
      els.sessionList.appendChild(li);
    });
    if (state.open === "session") positionPanel("session");
  }

  function workplaceOwner(term) {
    return byId(term.stationed_agent_id) || state.agents.find((agent) => workplaceOf(agent) === term.name);
  }

  function kindLabel(term) {
    const kind = (term && term.kind) || "shell";
    if (kind === "nested_cli") return "CLI";
    if (kind === "ssh_cli") return "SSH·CLI";
    if (kind === "ssh") return "SSH";
    if (kind === "shell") return "shell";
    return kind;
  }

  function kindTitle(term) {
    const kind = (term && term.kind) || "shell";
    if (kind === "nested_cli") return "CLI terminal";
    if (kind === "ssh_cli") return "Remote SSH CLI";
    if (kind === "ssh") return "SSH terminal";
    if (kind === "shell") return "Shell terminal";
    return kind;
  }

  function previewLines(text, count) {
    const lines = String(text || "").split("\n");
    return lines.slice(-(count || 12)).join("\n");
  }

  function paintSnapshots() {
    if (els.termGrid) {
      els.termGrid.querySelectorAll(".term-preview").forEach((card) => {
        const name = card.dataset.term;
        const screen = card.querySelector(".term-preview-screen pre");
        if (!name || !screen) return;
        const cached = state.snapshotByName[name];
        screen.textContent = previewLines(cached || "Waiting for live output…");
      });
    }
    if (els.termOutput && state.workspaceView === "expanded" && state.activeTerminal) {
      const cached = state.snapshotByName[state.activeTerminal] || "Waiting for live output…";
      const frame = els.termFrame;
      const pin = frame && (frame.scrollHeight - frame.scrollTop - frame.clientHeight < 48);
      if (els.termOutput.dataset.term !== state.activeTerminal || els.termOutput.textContent !== cached) {
        els.termOutput.textContent = cached;
        els.termOutput.dataset.term = state.activeTerminal;
      }
      if (pin) frame.scrollTop = frame.scrollHeight;
    }
  }

  function normalizeSnapshotText(text) {
    const raw = String(text || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
    if (!raw.trim()) return "";
    return raw.replace(/^\n+/, "");
  }

  let snapshotGen = 0;
  const snapshotRequests = new Map();

  function setCurrentSession(id) {
    if (!id || id === state.currentSession) return;
    state.currentSession = id;
    state.snapshotByName = Object.create(null);
    snapshotRequests.clear();
    snapshotGen++;
    state.lastSnapshotAt = 0;
    state.activeTerminal = null;
    state.workspaceView = "grid";
    state.terminals = [];
    if (els.termOutput) els.termOutput.textContent = "";
    if (els.termGrid) els.termGrid.replaceChildren();
    window.clearTimeout(termKeyFlush);
    termKeyFlush = 0;
    termKeyQueue = "";
    termKeyTarget = null;
  }

  function beginSnapshot(name) {
    const request = { session: state.currentSession };
    snapshotRequests.set(name, request);
    return request;
  }

  function currentSnapshot(name, request) {
    return request.session === state.currentSession && snapshotRequests.get(name) === request;
  }

  async function fetchSnapshot(name) {
    const request = beginSnapshot(name);
    try {
      const data = await json(`/api/terminals/${encodeURIComponent(name)}/snapshot?session=${encodeURIComponent(request.session)}`);
      if (!currentSnapshot(name, request)) return;
      state.snapshotByName[name] = normalizeSnapshotText(snapshotText(data)) || "(no recent output)";
    } catch (error) {
      if (currentSnapshot(name, request) && !state.snapshotByName[name]) {
        state.snapshotByName[name] = error.message || "Could not read this workplace.";
      }
    }
  }

  async function refreshSnapshot() {
    if (state.open !== "workspace") return;
    const gen = ++snapshotGen;
    const names = state.workspaceView === "expanded" && state.activeTerminal
      ? [state.activeTerminal]
      : workTerminals().map((term) => term.name);
    if (!names.length) {
      state.lastSnapshotAt = Date.now();
      return;
    }
    await Promise.all(names.map(fetchSnapshot));
    if (gen !== snapshotGen || state.open !== "workspace") return;
    paintSnapshots();
    state.lastSnapshotAt = Date.now();
    positionPanel("workspace");
  }

  function renderWorkspace() {
    const terminals = workTerminals();
    if (state.activeTerminal && !terminals.some((term) => term.name === state.activeTerminal)) {
      state.activeTerminal = null;
      state.workspaceView = "grid";
    }
    const expanded = state.workspaceView === "expanded" && state.activeTerminal;
    if (els.workspacePanel) els.workspacePanel.classList.toggle("is-focused", Boolean(expanded));
    if (els.termBack) els.termBack.hidden = !expanded;
    if (els.workspaceToolbar) els.workspaceToolbar.hidden = Boolean(expanded);
    if (els.termForm && expanded) els.termForm.hidden = true;
    if (els.workspaceHeading) {
      els.workspaceHeading.textContent = expanded ? state.activeTerminal : "Workspace";
    }
    if (els.termGrid) els.termGrid.hidden = Boolean(expanded);
    if (els.termStage) els.termStage.hidden = !expanded;

    if (!expanded && els.termGrid) {
      if (!terminals.length) {
        if (!els.termGrid.querySelector(".term-empty") || els.termGrid.children.length !== 1) {
          els.termGrid.innerHTML = "";
          const empty = document.createElement("p");
          empty.className = "term-empty";
          empty.textContent = "No terminals are visible in this session.";
          els.termGrid.appendChild(empty);
        }
      } else {
        const existingCards = Array.from(els.termGrid.querySelectorAll(":scope > .term-preview"));
        const sameOrder = existingCards.length === terminals.length
          && existingCards.every((card, index) => card.dataset.term === terminals[index].name);
        if (!sameOrder) els.termGrid.innerHTML = "";
        terminals.forEach((term, index) => {
          const owner = workplaceOwner(term);
          const status = owner ? presentationOf(owner) : "idle";
          let card = sameOrder ? existingCards[index] : null;
          if (!card) {
            card = document.createElement("button");
            card.type = "button";
            card.className = "term-preview";
            card.dataset.term = term.name;
            card.setAttribute("aria-label", `Open ${term.name}`);
            card.innerHTML = `
              <div class="term-preview-head">
                <span class="term-preview-name"></span>
                <span class="badge"></span>
              </div>
              <div class="term-preview-screen"><pre></pre></div>
              <div class="term-preview-foot">
                <span></span>
                <span></span>
              </div>`;
            card.addEventListener("click", (event) => {
              event.stopPropagation();
              expandTerminal(card.dataset.term, card);
            });
            els.termGrid.appendChild(card);
          }
          const nameEl = card.querySelector(".term-preview-name");
          const nameText = `${term.name} · ${kindLabel(term)}`;
          if (nameEl && nameEl.textContent !== nameText) nameEl.textContent = nameText;
          const badgeEl = card.querySelector(".badge");
          const badgeClass = `badge ${status}`;
          const badgeText = LABELS[status] || status;
          if (badgeEl) {
            if (badgeEl.className !== badgeClass) badgeEl.className = badgeClass;
            if (badgeEl.textContent !== badgeText) badgeEl.textContent = badgeText;
          }
          const cached = state.snapshotByName[term.name];
          const previewText = previewLines(cached || "Waiting for live output…");
          const preEl = card.querySelector("pre");
          if (preEl && preEl.textContent !== previewText) preEl.textContent = previewText;
          const foot = card.querySelectorAll(".term-preview-foot span");
          const footLeft = term.ssh_target
            ? `${kindTitle(term)} · ${term.ssh_target}`
            : kindTitle(term);
          const footRight = term.alive === false ? "Not live" : "Live";
          if (foot[0] && foot[0].textContent !== footLeft) foot[0].textContent = footLeft;
          if (foot[1] && foot[1].textContent !== footRight) foot[1].textContent = footRight;
        });
      }
    }

    if (expanded) {
      const current = terminals.find((term) => term.name === state.activeTerminal) || terminals[0];
      if (!current) {
        state.workspaceView = "grid";
        renderWorkspace();
        return;
      }
      const owner = workplaceOwner(current);
      const kind = current.kind || "shell";
      const isSsh = kind === "ssh" || kind === "ssh_cli";
      const cwd = current.last_cwd || "the current project folder";
      const bits = [];
      if (isSsh && current.ssh_target) {
        const sshLoc = current.ssh_port
          ? `${current.ssh_target}:${current.ssh_port}`
          : current.ssh_target;
        bits.push(`<span>SSH: ${escapeText(sshLoc)}</span>`);
        if (kind === "ssh_cli" && current.ssh_remote_cli) {
          bits.push(`<span>Remote CLI: ${escapeText(current.ssh_remote_cli)}</span>`);
        }
      } else {
        bits.push(`<span>CWD: ${escapeText(cwd)}</span>`);
      }
      bits.push(`<span>Stationed: ${escapeText(owner ? agentLabel(owner) : "none")}</span>`);
      if (current.parent) bits.push(`<span>Parent: ${escapeText(current.parent)}</span>`);
      bits.push(`<span>${escapeText(kindTitle(current))}</span>`);
      bits.push(`<span>${current.alive === false ? "Not live" : "Live"}</span>`);
      if (els.termMeta) els.termMeta.innerHTML = bits.join("");
      if (els.termFrame) {
        els.termFrame.setAttribute("aria-label", `${current.name} terminal`);
        els.termFrame.dataset.kind = kind;
        els.termFrame.dataset.alive = String(current.alive !== false);
      }
      if (els.termFocusHint) {
        els.termFocusHint.textContent = kind === "nested_cli"
          ? "Type to use the inner CLI"
          : kind === "ssh_cli"
            ? "Type to use the remote CLI"
            : kind === "ssh"
              ? "Type to use this SSH shell"
              : "Type to use this shell";
        if (current.alive === false) els.termFocusHint.textContent = "This terminal is not live";
      }
      if (els.termOutput) {
        const cached = state.snapshotByName[current.name] || "Waiting for live output…";
        els.termOutput.textContent = cached;
        els.termOutput.dataset.term = current.name;
      }
    }
    if (state.open === "workspace") positionPanel("workspace");
  }

  function expandTerminal(name, previewEl) {
    if (!name || state.workspaceAnimating) return;
    const from = previewEl ? previewEl.getBoundingClientRect() : null;
    state.workspaceView = "expanded";
    state.activeTerminal = name;
    state.workspaceAnimating = true;
    renderWorkspace();
    refreshSnapshot();
    const stage = els.termStage;
    const run = () => {
      positionPanel("workspace");
      if (from && stage && !stage.hidden) {
        const to = stage.getBoundingClientRect();
        const sx = Math.max(0.12, from.width / Math.max(to.width, 1));
        const sy = Math.max(0.12, from.height / Math.max(to.height, 1));
        const dx = from.left - to.left;
        const dy = from.top - to.top;
        stage.style.transition = "none";
        stage.style.transformOrigin = "top left";
        stage.style.transform = `translate(${dx}px, ${dy}px) scale(${sx}, ${sy})`;
        stage.style.opacity = "0.88";
        stage.dataset.animating = "expand";
        requestAnimationFrame(() => {
          requestAnimationFrame(() => {
            stage.style.transition = "transform 220ms cubic-bezier(.22,.7,.25,1), opacity 180ms cubic-bezier(.22,.7,.25,1)";
            stage.style.transform = "none";
            stage.style.opacity = "1";
          });
        });
        window.setTimeout(() => {
          stage.style.transition = "";
          stage.style.transform = "";
          stage.style.opacity = "";
          delete stage.dataset.animating;
          state.workspaceAnimating = false;
          if (els.termFrame) els.termFrame.focus();
        }, 230);
      } else {
        state.workspaceAnimating = false;
        if (els.termFrame) els.termFrame.focus();
      }
    };
    requestAnimationFrame(run);
  }

  function collapseTerminal() {
    if (state.workspaceView !== "expanded" && !(els.termStage && !els.termStage.hidden)) return;
    const stage = els.termStage;
    const finish = () => {
      if (stage) {
        stage.style.transition = "";
        stage.style.transform = "";
        stage.style.opacity = "";
        delete stage.dataset.animating;
      }
      state.workspaceView = "grid";
      state.activeTerminal = null;
      state.workspaceAnimating = false;
      renderWorkspace();
      refreshSnapshot();
      positionPanel("workspace");
    };
    if (stage && !stage.hidden) {
      state.workspaceAnimating = true;
      state.workspaceView = "grid";
      stage.dataset.animating = "collapse";
      stage.style.transition = "transform 200ms cubic-bezier(.22,.7,.25,1), opacity 160ms cubic-bezier(.22,.7,.25,1)";
      stage.style.transformOrigin = "top center";
      stage.style.transform = "scale(0.96)";
      stage.style.opacity = "0";
      window.setTimeout(finish, 200);
      return;
    }
    finish();
  }

  function encodeTermKey(event) {
    if (event.isComposing || event.key === "Process") return "";
    if (event.metaKey) return "";
    const key = event.key;
    if (["Shift", "Control", "Alt", "Meta", "CapsLock", "NumLock", "ScrollLock"].includes(key)) return "";
    if (event.ctrlKey && !event.altKey) {
      if (key.length === 1) {
        const code = key.toUpperCase().charCodeAt(0);
        if (code >= 64 && code <= 95) return String.fromCharCode(code - 64);
      }
      if (key === "Enter") return "\n";
      return "";
    }
    if (key === "Enter") return "\n";
    if (key === "Tab") return "\t";
    if (key === "Backspace") return "\x7f";
    if (key === "Escape") return "\x1b";
    if (key === "Delete") return "\x1b[3~";
    if (key === "ArrowUp") return "\x1b[A";
    if (key === "ArrowDown") return "\x1b[B";
    if (key === "ArrowRight") return "\x1b[C";
    if (key === "ArrowLeft") return "\x1b[D";
    if (key === "Home") return "\x1b[H";
    if (key === "End") return "\x1b[F";
    if (key === "PageUp") return "\x1b[5~";
    if (key === "PageDown") return "\x1b[6~";
    if (key.length === 1) return key;
    return "";
  }

  let termKeyQueue = "";
  let termKeyTarget = null;
  let termKeyFlush = 0;

  function queueTermKeys(keys) {
    if (!keys || state.workspaceView !== "expanded" || !state.activeTerminal) return;
    if (termKeyTarget !== state.activeTerminal) {
      termKeyQueue = "";
      termKeyTarget = state.activeTerminal;
    }
    termKeyQueue += keys;
    if (!termKeyFlush) termKeyFlush = window.setTimeout(flushTermKeys, 16);
  }

  async function flushTermKeys() {
    termKeyFlush = 0;
    const keys = termKeyQueue;
    termKeyQueue = "";
    const name = termKeyTarget;
    termKeyTarget = null;
    if (!keys || !name || name !== state.activeTerminal) return;
    const request = beginSnapshot(name);
    try {
      const result = await json("/api/terminals/input", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, keys, session: request.session }),
      });
      if (request.session !== state.currentSession) return;
      if (currentSnapshot(name, request) && result && typeof result.output === "string") {
        state.snapshotByName[name] = normalizeSnapshotText(result.output) || "(no recent output)";
        paintSnapshots();
      }
      [60, 220, 520].forEach((ms) => {
        window.setTimeout(() => {
          if (state.open === "workspace") refreshSnapshot();
        }, ms);
      });
    } catch (error) {
      if (!currentSnapshot(name, request)) return;
      if (error && error.status === 404 && String(error.message || "").toLowerCase() === "not found") {
        appendSystem("Terminal input is unavailable on this com server or host CLI. Restart com and update laintas-cli to v2.4.0+.");
      } else {
        appendSystem(error.message || "Could not type into that terminal.");
      }
    }
  }

  function handleTermKeydown(event) {
    if (state.open !== "workspace" || state.workspaceView !== "expanded") return;
    if (event.key === "Escape") {
      event.preventDefault();
      collapseTerminal();
      return;
    }
    if (els.termFrame && els.termFrame.dataset.alive === "false") return;
    const keys = encodeTermKey(event);
    if (!keys) return;
    event.preventDefault();
    queueTermKeys(keys);
  }

  function threadScroller() {
    return els.canvas || (els.thread && els.thread.parentElement);
  }

  function isNearBottom(node, slop) {
    if (!node) return true;
    return node.scrollHeight - node.scrollTop - node.clientHeight <= (slop || 48);
  }

  function syncOverlayScrollbar() {
    const canvas = threadScroller();
    const track = els.threadScroll;
    const thumb = els.threadScrollThumb;
    if (!canvas || !track || !thumb) return;
    const ch = canvas.clientHeight;
    const sh = canvas.scrollHeight;
    const st = canvas.scrollTop;
    if (sh <= ch + 8) {
      track.hidden = true;
      return;
    }
    track.hidden = false;
    const trackH = track.clientHeight || Math.max(0, ch - 24);
    const thumbH = Math.max(28, (ch / sh) * trackH);
    const maxTop = Math.max(0, trackH - thumbH);
    const top = sh === ch ? 0 : (st / (sh - ch)) * maxTop;
    thumb.style.height = `${Math.round(thumbH)}px`;
    thumb.style.transform = `translateY(${Math.round(top)}px)`;
  }

  function syncJumpLatest() {
    const canvas = threadScroller();
    if (!canvas || !els.jumpLatest) return;
    const canScroll = canvas.scrollHeight > canvas.clientHeight + 8;
    const atBottom = isNearBottom(canvas);
    state.stickToBottom = atBottom;
    const show = canScroll && !atBottom;
    els.jumpLatest.hidden = !show;
    els.jumpLatest.classList.toggle("is-visible", show);
    if (show) els.jumpLatest.setAttribute("aria-label", "Jump to latest");
    syncOverlayScrollbar();
  }

  function jumpToLatest() {
    const canvas = threadScroller();
    if (!canvas) return;
    state.stickToBottom = true;
    canvas.scrollTo({ top: canvas.scrollHeight, behavior: "smooth" });
    window.setTimeout(syncJumpLatest, 240);
  }

  function pinThreadIfNeeded(force) {
    const canvas = threadScroller();
    if (!canvas) return;
    if (force || state.stickToBottom) {
      canvas.scrollTop = canvas.scrollHeight;
      state.stickToBottom = true;
    }
    syncJumpLatest();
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
    state.currentUserTurn = 0;
    // Keep the host-bridge event cursor. Resetting it to 0 replays every
    // previous stream into the session we just switched to.
  }

  function appendMessage({ role, name, agent, text, time, pending, id, kind, failed, animate = true }) {
    clearEmpty();
    const row = document.createElement("div");
    row.className = "msg " + (role === "user" ? "user" : "agent");
    if (!animate) row.className += " no-anim";
    if (pending) row.className += " pending";
    if (failed || kind === "turn_failed") row.className += " is-failed";
    if (id) row.dataset.id = id;
    if (role === "user") {
      state.currentUserTurn = (state.currentUserTurn || 0) + 1;
      row.dataset.turn = String(state.currentUserTurn);
    }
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
    pinThreadIfNeeded(role === "user");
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
    pinThreadIfNeeded(false);
  }

  function primaryAgent() {
    return state.agents.find((agent) => agent.role === "primary" || agent.id === "primary") || state.agents[0];
  }

  function speakingAgent(preferredId) {
    const id = preferredId || state.chatAgentId;
    return (id && byId(id)) || primaryAgent();
  }

  async function loadRoster() {
    const cache = state.snapshotByName;
    const roster = await json("/api/roster");
    if (cache !== state.snapshotByName) return;
    setCurrentSession(roster.session);
    state.agents = roster.agents || [];
    state.terminals = roster.terminals || [];
    if (roster.presets) state.presets = roster.presets;
    if (roster.chat_agent_id) state.chatAgentId = roster.chat_agent_id;
    syncTalkUi();
  }

  async function loadSessions() {
    const cache = state.snapshotByName;
    const data = await json("/api/sessions");
    if (cache !== state.snapshotByName) return data;
    state.sessions = data.sessions || [];
    setCurrentSession(data.current);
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

  let transcriptReloadGen = 0;

  function transcriptSignature(items) {
    return (items || [])
      .filter((item) => item && item.content)
      .map((item) => `${item.role === "user" ? "u" : "a"}:${stripTrailingDone(item.content).trim()}`);
  }

  function domTranscriptSignature() {
    if (!els.thread) return [];
    return Array.from(els.thread.querySelectorAll(":scope > .msg.user, :scope > .msg.agent"))
      .map((row) => {
        const role = row.classList.contains("user") ? "u" : "a";
        const bubble = row.querySelector(".bubble");
        const raw = (bubble && (bubble.dataset.raw || bubble.textContent)) || "";
        return `${role}:${stripTrailingDone(raw).trim()}`;
      });
  }

  function renderTranscriptItems(data, { animate = false } = {}) {
    const items = (data && (data.messages || data.items || data.transcript)) || [];
    const speakerId = data && data.agent_id;
    state.currentUserTurn = 0;
    items.forEach((item) => {
      if (!item || !item.content) return;
      const role = item.role === "user" ? "user" : "agent";
      const agent = role === "agent" ? speakingAgent(item.agent_id || speakerId) : null;
      appendMessage({
        role,
        name: role === "agent" ? agentLabel(agent || { name: "primary" }) : "You",
        agent,
        text: item.content,
        kind: item.kind,
        failed: item.kind === "turn_failed",
        animate,
      });
    });
  }

  async function loadTranscript() {
    try {
      const data = await json("/api/transcript");
      renderTranscriptItems(data, { animate: false });
    } catch (_) {
      // A missing transcript is fine on first boot.
    }
    ensureEmptyState();
    stampUserTurns();
    restoreApprovalCards({ animate: false });
  }

  async function switchSession(id) {
    try {
      await json("/api/sessions/switch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      });
      setCurrentSession(id);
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
      const closed = await json("/api/sessions/close", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      });
      const stayed = state.currentSession === id;
      setCurrentSession(closed.current);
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
    const gen = ++transcriptReloadGen;
    const seq = state.seq;
    let data = null;
    try {
      data = await json("/api/transcript");
    } catch (_) {
      return;
    }
    if (gen !== transcriptReloadGen) return;
    const items = (data && (data.messages || data.items || data.transcript)) || [];
    const incoming = transcriptSignature(items);
    const current = domTranscriptSignature();
    const unchanged = incoming.length === current.length
      && incoming.every((val, idx) => val === current[idx]);
    state.streaming = null;
    if (!unchanged) {
      const scroller = threadScroller();
      const prevTop = scroller ? scroller.scrollTop : 0;
      const atBottom = isNearBottom(scroller);
      els.thread.innerHTML = "";
      state.currentUserTurn = 0;
      renderTranscriptItems(data, { animate: false });
      ensureEmptyState();
      stampUserTurns();
      restoreApprovalCards({ animate: false });
      if (scroller) {
        scroller.scrollTop = atBottom ? scroller.scrollHeight : prevTop;
      }
    } else {
      stampUserTurns();
      restoreApprovalCards({ animate: false });
    }
    state.seq = Math.max(state.seq, seq);
  }

  function handleEvents(events) {
    let finished = false;
    (events || []).forEach((event) => {
      const type = event.type;
      const eventAgentId = event.agent_id || (event.meta || {}).agent_id;
      if (eventAgentId && state.chatAgentId && eventAgentId !== state.chatAgentId
          && (type === "ai_stream" || type === "ai_end" || type === "final")) {
        return;
      }
      if (type === "ai_stream") {
        if (!state.streaming) {
          const agent = speakingAgent(eventAgentId);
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
        pinThreadIfNeeded(false);
      } else if (type === "ai_end") {
        if (state.streaming) {
          const bubble = state.streaming.querySelector(".bubble");
          fillBubble(bubble, bubble.dataset.raw || bubble.textContent || "", { markdown: true });
        }
        state.streaming = null;
      } else if (type === "needs-approval" || type === "approval_requested") {
        const meta = event.meta || {};
        const target = meta.targetReqId || event.reqId;
        const detail = meta.command || meta.summary || event.content || "A command needs approval.";
        showApproval({
          targetReqId: target,
          command: detail,
          cwd: meta.cwd || "",
          autoApproveAfter: meta.autoApproveAfter,
          kind: meta.kind || "",
          path: meta.path || "",
          preview: meta.preview || meta.diff || "",
        });
      } else if (type === "approval-decided") {
        const meta = event.meta || {};
        const decided = String(meta.decision || event.decision || "").toLowerCase();
        hideApproval(meta.targetReqId, decided === "approve" ? "approve" : (decided ? "reject" : undefined));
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
            const agent = speakingAgent(eventAgentId);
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
      const events = data.events || [];
      if (typeof data.seq === "number") state.seq = data.seq;
      if (!state.seqReady) {
        state.seqReady = true;
      } else {
        handleEvents(events);
      }
    } catch (_) {
      // Keep the UI usable if the bridge is briefly down.
    }
    try {
      await loadRoster();
      renderHeader();
      if (state.open === "team") renderTeam();
      if (state.open === "workspace") {
        if (!state.workspaceAnimating) renderWorkspace();
        if (Date.now() - (state.lastSnapshotAt || 0) > 700) refreshSnapshot();
      }
      if (state.open === "settings") renderSettingsChrome();
      if (state.open) positionPanel(state.open);
      refreshThreadAvatars();
      refreshApprovals().catch(() => {});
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
      if (state.open === "session") { renderSessions(); renderSessionEditor(); }
      if (state.open === "settings") loadSettingsPanel().catch(() => {});
    });
  });
  document.querySelectorAll(".close-panel").forEach((button) => {
    button.addEventListener("click", () => setOpen(null));
  });
  document.addEventListener("click", (event) => {
    if (!state.open) return;
    const panel = panels[state.open];
    const target = event.target;
    if (target && target.nodeType === 1 && !document.contains(target)) return;
    if (panel && panel.contains(target)) return;
    if (Object.values(triggers).some((node) => node.contains(target))) return;
    setOpen(null);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    if (state.open === "workspace" && state.workspaceView === "expanded") {
      event.preventDefault();
      collapseTerminal();
      return;
    }
    setOpen(null);
  });
  window.addEventListener("resize", () => {
    if (state.open) positionPanel(state.open);
    syncJumpLatest();
  });
  if (els.termBack) {
    els.termBack.addEventListener("click", (event) => {
      event.stopPropagation();
      collapseTerminal();
    });
  }
  if (els.termFrame) {
    els.termFrame.addEventListener("keydown", handleTermKeydown);
    els.termFrame.addEventListener("mousedown", (event) => {
      event.stopPropagation();
      els.termFrame.focus();
    });
    els.termFrame.addEventListener("focus", () => els.termFrame.classList.add("is-focused"));
    els.termFrame.addEventListener("blur", () => els.termFrame.classList.remove("is-focused"));
  }
  if (els.canvas) {
    let scrollFade = 0;
    els.canvas.addEventListener("scroll", () => {
      const stage = els.canvas.parentElement;
      if (stage) {
        stage.classList.add("is-scrolling");
        window.clearTimeout(scrollFade);
        scrollFade = window.setTimeout(() => stage.classList.remove("is-scrolling"), 700);
      }
      syncJumpLatest();
    }, { passive: true });
  }
  if (els.jumpLatest) {
    els.jumpLatest.addEventListener("click", (event) => {
      event.preventDefault();
      jumpToLatest();
    });
  }
  if (els.threadScrollThumb && els.canvas) {
    els.threadScrollThumb.addEventListener("mousedown", (event) => {
      event.preventDefault();
      event.stopPropagation();
      const track = els.threadScroll;
      const canvas = els.canvas;
      const startY = event.clientY;
      const startTop = canvas.scrollTop;
      const trackH = track.clientHeight;
      const sh = canvas.scrollHeight;
      const ch = canvas.clientHeight;
      const thumbH = els.threadScrollThumb.offsetHeight;
      const maxTop = Math.max(0, trackH - thumbH);
      if (els.threadScroll) els.threadScroll.classList.add("is-dragging");
      const move = (ev) => {
        const delta = ev.clientY - startY;
        const ratio = maxTop ? delta / maxTop : 0;
        canvas.scrollTop = startTop + ratio * (sh - ch);
      };
      const up = () => {
        window.removeEventListener("mousemove", move);
        window.removeEventListener("mouseup", up);
        if (els.threadScroll) els.threadScroll.classList.remove("is-dragging");
      };
      window.addEventListener("mousemove", move);
      window.addEventListener("mouseup", up);
    });
  }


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

  function setHiringMode(on, title) {
    if (!els.teamPanel) return;
    els.teamPanel.classList.toggle("is-hiring", Boolean(on));
    const heading = els.teamPanel.querySelector(".panel-head h2");
    if (heading) heading.textContent = on ? (title || "Hire teammate") : "Team";
    if (!on && els.editForm) els.editForm.hidden = true;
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
    if (els.editForm) els.editForm.hidden = true;
    setHiringMode(true, "Hire teammate");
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

  function syncTermFormFields() {
    if (!els.termForm) return;
    const kindInput = els.termForm.querySelector('input[name="term-kind"]:checked');
    const kind = (kindInput && kindInput.value) || "cli";
    const isSsh = kind === "ssh" || kind === "ssh_cli";
    if (els.termSshFields) els.termSshFields.hidden = !isSsh;
    if (els.termSshTarget) els.termSshTarget.required = isSsh;
    if (els.termSshRemoteCliWrap) els.termSshRemoteCliWrap.hidden = kind !== "ssh_cli";
  }

  if (els.termForm) {
    els.termForm.querySelectorAll('input[name="term-kind"]').forEach((radio) => {
      radio.addEventListener("change", syncTermFormFields);
    });
    syncTermFormFields();
    els.termForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const name = els.termName.value.trim();
      if (!name) return;
      const kindInput = els.termForm.querySelector('input[name="term-kind"]:checked');
      const kind = (kindInput && kindInput.value) || "cli";
      const payload = { name, kind };
      if (kind === "ssh" || kind === "ssh_cli") {
        const sshTarget = els.termSshTarget ? els.termSshTarget.value.trim() : "";
        if (!sshTarget) {
          appendSystem("Enter an SSH target such as user@host.");
          if (els.termSshTarget) els.termSshTarget.focus();
          return;
        }
        payload.ssh_target = sshTarget;
        const sshPortRaw = els.termSshPort ? els.termSshPort.value.trim() : "";
        if (sshPortRaw) payload.ssh_port = Number(sshPortRaw);
        const sshIdentity = els.termSshIdentity ? els.termSshIdentity.value.trim() : "";
        if (sshIdentity) payload.ssh_identity = sshIdentity;
        if (kind === "ssh_cli") {
          const remoteCli = els.termSshRemoteCli ? els.termSshRemoteCli.value.trim() : "";
          if (remoteCli) payload.ssh_remote_cli = remoteCli;
        }
      }
      try {
        await json("/api/terminals", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        els.termName.value = "";
        if (els.termSshTarget) els.termSshTarget.value = "";
        if (els.termSshPort) els.termSshPort.value = "";
        if (els.termSshIdentity) els.termSshIdentity.value = "";
        if (els.termSshRemoteCli) els.termSshRemoteCli.value = "";
        toggleForm(els.termForm, false);
        state.workspaceView = "grid";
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
      const created = await json("/api/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: user, title: user, agent_ids: agentIds }),
      });
      setCurrentSession(created.current || created.session);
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
      setCurrentSession(boot.session);
      state.hostConfigured = Boolean(boot.host_bridge_configured);
      state.appConfigured = Boolean(boot.app_bridge_configured);
      if (boot.appearance && boot.appearance.theme) applyTheme(boot.appearance.theme);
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
    pinThreadIfNeeded(true);
    loadSettingsPanel().catch(() => {});
    schedulePoll();
  }


  function applyTheme(theme) {
    const next = theme === "dark" ? "dark" : "light";
    state.theme = next;
    document.documentElement.setAttribute("data-theme", next);
    document.querySelectorAll('input[name="theme"]').forEach((input) => {
      input.checked = input.value === next;
    });
  }

  async function saveTheme(theme) {
    applyTheme(theme);
    try {
      await json("/api/appearance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ theme: state.theme }),
      });
    } catch (error) {
      appendSystem(error.message || "Could not save the appearance.");
    }
  }

  function renderSettingsChrome() {
    if (els.settingsBadge) {
      const unread = state.messageUnread || 0;
      els.settingsBadge.hidden = unread < 1;
      els.settingsBadge.textContent = unread > 9 ? "9+" : String(unread);
    }
  }

  function renderModes() {
    if (!els.modeList) return;
    els.modeList.innerHTML = "";
    (state.modes || []).forEach((mode) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "mode-item";
      button.setAttribute("aria-pressed", String(mode.name === state.activeMode));
      button.innerHTML = "<strong></strong><span></span>";
      button.querySelector("strong").textContent = mode.title || (mode.name || "").toUpperCase();
      button.querySelector("span").textContent = mode.description || "";
      button.addEventListener("click", () => setMode(mode.name));
      els.modeList.appendChild(button);
    });
  }

  function renderMessages() {
    if (!els.messageList) return;
    els.messageList.innerHTML = "";
    const items = state.messages || [];
    if (!items.length) {
      const empty = document.createElement("li");
      empty.className = "message-card";
      empty.innerHTML = "<p></p>";
      empty.querySelector("p").textContent = "No CLI messages right now.";
      els.messageList.appendChild(empty);
      return;
    }
    items.forEach((item) => {
      const li = document.createElement("li");
      li.className = "message-card" + (item.read ? "" : " is-unread");
      li.innerHTML = "<h5></h5><p></p><div class=\"message-row\"></div>";
      li.querySelector("h5").textContent = item.title || item.key;
      li.querySelector("p").textContent = item.body || "";
      const row = li.querySelector(".message-row");
      if (!item.read) {
        const read = document.createElement("button");
        read.type = "button";
        read.className = "text-btn";
        read.textContent = "Mark read";
        read.addEventListener("click", () => actMessage("read", item.key));
        row.appendChild(read);
      }
      const dismiss = document.createElement("button");
      dismiss.type = "button";
      dismiss.className = "text-btn";
      dismiss.textContent = "Dismiss";
      dismiss.addEventListener("click", () => actMessage("dismiss", item.key));
      row.appendChild(dismiss);
      els.messageList.appendChild(li);
    });
    renderSettingsChrome();
  }

  async function loadSettingsPanel() {
    try {
      const modes = await json("/api/modes");
      state.modes = modes.modes || [];
      state.activeMode = modes.active || "act";
    } catch (_) {}
    try {
      const mail = await json("/api/messages");
      state.messages = mail.items || [];
      state.messageUnread = mail.unread || 0;
    } catch (_) {}
    renderModes();
    renderMessages();
    renderSettingsChrome();
    if (state.open === "settings") positionPanel("settings");
  }

  async function setMode(name) {
    try {
      const result = await json("/api/modes", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: name }),
      });
      state.activeMode = result.active || name;
      if (result.message) appendSystem(result.message);
      await loadSettingsPanel();
    } catch (error) {
      appendSystem(error.message || "Could not switch mode.");
    }
  }

  async function actMessage(action, key) {
    try {
      const mail = await json("/api/messages", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, key }),
      });
      state.messages = mail.items || [];
      state.messageUnread = mail.unread || 0;
      renderMessages();
    } catch (error) {
      appendSystem(error.message || "Could not update messages.");
    }
  }

  function approvalSeconds(value) {
    const n = Number(value);
    return Number.isFinite(n) && n > 0 ? Math.round(n) : 0;
  }

  function isLongApprovalText(text) {
    const s = String(text || "");
    return s.length > 400 || s.split("\n").length > 8;
  }

  function previewApprovalText(text) {
    const value = String(text || "");
    const lines = value.split("\n");
    if (lines.length > 8) return lines.slice(0, 8).join("\n") + "\n…";
    if (value.length > 400) return value.slice(0, 400) + "…";
    return value;
  }

  function approvalTitle(item, decision) {
    if (decision === "approve") return "You approved";
    if (decision === "reject") return "You rejected";
    if (item && item.kind === "write") return "Approve file write";
    if (item && item.kind === "delete") return "Approve delete";
    return "Approval needed";
  }

  function approvalBodyText(item) {
    if (!item) return "";
    if (item.preview) return String(item.preview);
    return String(item.command || "A command needs approval.");
  }

  function appendApprovalBody(parent, item, { collapsed } = {}) {
    if (item && item.path) {
      const path = document.createElement("p");
      path.className = "cwd";
      path.textContent = item.path;
      parent.appendChild(path);
    }
    const full = approvalBodyText(item);
    const pre = document.createElement("pre");
    pre.className = "command";
    const long = isLongApprovalText(full);
    pre.textContent = long ? previewApprovalText(full) : full;
    parent.appendChild(pre);
    if (item && item.cwd && item.kind !== "write") {
      const cwd = document.createElement("p");
      cwd.className = "cwd";
      cwd.textContent = `Working directory: ${item.cwd}`;
      parent.appendChild(cwd);
    }
    if (!long) return;
    pre.classList.add("is-collapsible");
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "text-btn approval-toggle";
    toggle.textContent = "Show more";
    let expanded = false;
    toggle.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      expanded = !expanded;
      pre.textContent = expanded ? full : previewApprovalText(full);
      pre.classList.toggle("is-expanded", expanded);
      toggle.textContent = expanded ? "Show less" : "Show more";
    });
    parent.appendChild(toggle);
  }

  function approvalActionButtons(item) {
    const actions = document.createElement("div");
    actions.className = "approval-actions";
    const reject = document.createElement("button");
    reject.type = "button";
    reject.dataset.decision = "reject";
    reject.textContent = "Reject";
    reject.addEventListener("click", () => respondApproval(item.targetReqId, "reject"));
    const approve = document.createElement("button");
    approve.type = "button";
    approve.dataset.decision = "approve";
    approve.textContent = "Approve";
    approve.addEventListener("click", () => respondApproval(item.targetReqId, "approve"));
    actions.append(reject, approve);
    return actions;
  }

  function fillApprovalBody(root, item, { sticky } = {}) {
    root.innerHTML = "";
    const title = document.createElement("h3");
    title.textContent = approvalTitle(item);
    if (sticky) {
      root.classList.add("is-compact");
      const command = document.createElement("pre");
      command.className = "command";
      command.textContent = item.path || previewApprovalText(approvalBodyText(item));
      root.append(title, command, approvalActionButtons(item));
      return;
    }
    root.classList.remove("is-compact");
    root.appendChild(title);
    appendApprovalBody(root, item);
    const seconds = approvalSeconds(item && item.autoApproveAfter);
    if (seconds) {
      const note = document.createElement("p");
      note.className = "approval-note";
      note.textContent = `If you don't respond, this will be approved automatically in ${seconds} seconds.`;
      root.appendChild(note);
    }
    root.appendChild(approvalActionButtons(item));
  }

  function userRowText(row) {
    const bubble = row && row.querySelector(".bubble");
    return String((bubble && (bubble.dataset.raw || bubble.textContent)) || "").trim();
  }

  function latestUserRow() {
    if (!els.thread) return null;
    const users = els.thread.querySelectorAll(".msg.user");
    return users.length ? users[users.length - 1] : null;
  }

  function stampUserTurns() {
    let n = 0;
    els.thread.querySelectorAll(".msg.user").forEach((row) => {
      n += 1;
      row.dataset.turn = String(n);
    });
    state.currentUserTurn = n;
  }

  function placeApprovalRow(row, item, force) {
    if (!els.thread || !row) return;
    if (!force && row.parentNode === els.thread) return;
    const users = Array.from(els.thread.querySelectorAll(".msg.user"));
    const turn = item && item.turn;
    const anchorText = String((item && item.anchorText) || "").trim();
    let anchor = turn ? els.thread.querySelector(`.msg.user[data-turn="${turn}"]`) : null;
    if (anchorText && (!anchor || userRowText(anchor) !== anchorText)) {
      const matched = users.slice().reverse().find((node) => userRowText(node) === anchorText);
      if (matched) anchor = matched;
    }
    if (!anchor && users.length) {
      anchor = users[users.length - 1];
    }
    if (!anchor) {
      els.thread.appendChild(row);
      return;
    }
    let after = anchor;
    let next = anchor.nextElementSibling;
    while (next && next !== row && next.classList.contains("approval")) {
      after = next;
      next = next.nextElementSibling;
    }
    if (row.previousElementSibling === after && row.parentNode === els.thread) return;
    after.after(row);
  }

  function upsertApprovalCard(item, decision, { animate = true } = {}) {
    if (!els.thread || !item || !item.targetReqId) return;
    clearEmpty();
    let row = els.thread.querySelector(`.msg.approval[data-approval-id="${item.targetReqId}"]`);
    if (!row) {
      row = document.createElement("div");
      row.dataset.approvalId = item.targetReqId;
    }
    row.className = "msg approval" + (decision ? " is-mine" : "") + (animate ? "" : " no-anim");
    const card = document.createElement("div");
    card.className = "approval-card" + (decision ? ` is-decided is-${decision}` : "");
    const title = document.createElement("h3");
    title.textContent = approvalTitle(item, decision);
    card.appendChild(title);
    appendApprovalBody(card, item);
    if (decision) {
      const status = document.createElement("p");
      status.className = "decision";
      status.textContent = decision === "approve" ? "Approved" : "Rejected";
      card.appendChild(status);
    } else {
      const seconds = approvalSeconds(item.autoApproveAfter);
      if (seconds) {
        const note = document.createElement("p");
        note.className = "approval-note";
        note.textContent = `If you don't respond, this will be approved automatically in ${seconds} seconds.`;
        card.appendChild(note);
      }
      card.appendChild(approvalActionButtons(item));
    }
    row.innerHTML = "";
    row.appendChild(card);
    placeApprovalRow(row, item, !row.parentNode);
    pinThreadIfNeeded(true);
  }

  function syncApprovalDock() {
    if (!els.approvalDock) return;
    const live = (state.approvals || [])[0];
    if (live) {
      els.approvalDock.hidden = false;
      fillApprovalBody(els.approvalDock, live, { sticky: true });
      return;
    }
    els.approvalDock.hidden = true;
    els.approvalDock.innerHTML = "";
    els.approvalDock.classList.remove("is-compact");
  }

  function showApproval(item) {
    if (!item || !item.targetReqId) return;
    const existing = state.approvals.find((row) => row.targetReqId === item.targetReqId);
    const latest = latestUserRow();
    const liveTurn = latest ? Number(latest.dataset.turn || 0) : state.currentUserTurn;
    if (!item.turn) item.turn = (existing && existing.turn) || liveTurn || state.currentUserTurn;
    if (!item.anchorText) {
      item.anchorText = (existing && existing.anchorText) || (latest ? userRowText(latest) : "");
    }
    const bodyChanged = !(existing
      && existing.command === item.command
      && (existing.preview || "") === (item.preview || "")
      && (existing.path || "") === (item.path || ""));
    if (!existing) state.approvals.push(item);
    else Object.assign(existing, item);
    const row = els.thread && els.thread.querySelector(`.msg.approval[data-approval-id="${item.targetReqId}"]`);
    const pendingOpen = row && !row.classList.contains("is-mine");
    if (!pendingOpen || bodyChanged) upsertApprovalCard(item);
    syncApprovalDock();
  }

  function hideApproval(target, decision) {
    if (!target) {
      syncApprovalDock();
      return;
    }
    const decided = state.approvals.find((item) => item.targetReqId === target)
      || state.approvalHistory.find((item) => item.targetReqId === target)
      || null;
    state.approvals = state.approvals.filter((item) => item.targetReqId !== target);
    if (decided && decision) {
      const rec = { ...decided, decision };
      state.approvalHistory = state.approvalHistory.filter((item) => item.targetReqId !== rec.targetReqId);
      state.approvalHistory.push(rec);
      if (state.approvalHistory.length > 8) state.approvalHistory.shift();
      upsertApprovalCard(rec, decision);
    }
    syncApprovalDock();
  }

  function restoreApprovalCards({ animate = false } = {}) {
    (state.approvals || []).forEach((item) => upsertApprovalCard(item, undefined, { animate }));
    const pendingIds = new Set((state.approvals || []).map((item) => item.targetReqId));
    const last = (state.approvalHistory || []).slice().reverse().find((item) => !pendingIds.has(item.targetReqId));
    if (last) upsertApprovalCard(last, last.decision, { animate });
    syncApprovalDock();
  }

  async function respondApproval(targetReqId, decision) {
    const resolved = decision === "approve" ? "approve" : "reject";
    hideApproval(targetReqId, resolved);
    try {
      await json("/api/approval", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ targetReqId, decision: resolved }),
      });
    } catch (error) {
      const rec = state.approvalHistory.find((item) => item.targetReqId === targetReqId);
      if (rec) {
        state.approvalHistory = state.approvalHistory.filter((item) => item.targetReqId !== targetReqId);
        showApproval(rec);
      }
      appendSystem(error.message || "Could not send the approval response.");
    }
  }

  async function refreshApprovals() {
    try {
      const data = await json("/api/approvals");
      const items = data.items || [];
      const live = new Set(items.map((item) => item.targetReqId).filter(Boolean));
      items.forEach((item) => {
        if (item.targetReqId && (item.command || item.preview || item.path)) showApproval(item);
      });
      (state.approvals || []).slice().forEach((item) => {
        if (item.targetReqId && !live.has(item.targetReqId)) hideApproval(item.targetReqId);
      });
      document.querySelectorAll(".msg.approval").forEach((row) => {
        const id = row.dataset.approvalId;
        if (!id || live.has(id)) return;
        if ((state.approvalHistory || []).some((item) => item.targetReqId === id)) return;
        row.remove();
      });
      syncApprovalDock();
    } catch (_) {}
  }

  function currentMemberSession() {
    return (state.sessions || []).find((session) => session.current && session.kind === "members") || null;
  }

  function renderSessionEditor() {
    if (!els.sessionEdit) return;
    const session = currentMemberSession();
    if (!session) {
      els.sessionEdit.hidden = true;
      return;
    }
    const ids = new Set(session.agent_ids || []);
    state.memberIds = [...ids];
    if (els.sessionEditMembers) {
      // Reuse the create-session picker look, bound to session-edit-members.
      const mount = els.sessionEditMembers;
      mount.innerHTML = "";
      (state.availableAgents || state.agents || []).forEach((agent) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "member-card" + (ids.has(agent.id) ? " is-on" : "");
        button.setAttribute("aria-pressed", String(ids.has(agent.id)));
        button.innerHTML = `<span class="av"><img alt=""></span><span></span>`;
        const img = button.querySelector("img");
        const full = byId(agent.id) || agent;
        img.src = avatarUrl(full, presentationOf(full));
        button.querySelector("span:last-child").textContent = agentLabel(full);
        button.addEventListener("click", () => {
          if (ids.has(agent.id)) ids.delete(agent.id);
          else ids.add(agent.id);
          state.memberIds = [...ids];
          renderSessionEditor();
        });
        mount.appendChild(button);
      });
    }
  }

  async function saveSessionMembers() {
    const session = currentMemberSession();
    if (!session) return;
    const ids = state.memberIds.length ? state.memberIds : ["primary"];
    try {
      const created = await json("/api/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: session.id, title: session.title, agent_ids: ids }),
      });
      await loadSessions();
      await loadRoster();
      renderSessions();
      renderSessionEditor();
      renderAll();
      await loadTranscript();
    } catch (error) {
      appendSystem(error.message || "Could not update session membership.");
    }
  }

  function selectedEditRole() {
    const id = els.editProfile ? els.editProfile.value : "";
    return (state.hireOptions.roles || []).find((role) => (role.id || "") === id) || { id: "", title: "General Agent", description: "General-purpose autonomous employee.", allowed_tools: [] };
  }

  function updateEditProfileSummary() {
    const role = selectedEditRole();
    const allTools = state.hireOptions.tools || [];
    if (els.editProfileDesc) {
      els.editProfileDesc.textContent = role.description || (role.id ? "" : "General-purpose autonomous employee.");
    }
    if (els.editToolsPresetLabel) {
      if (role.id && (role.allowed_tools || []).length) {
        const n = role.allowed_tools.length;
        els.editToolsPresetLabel.textContent = `Use this profile’s ${n} tool${n === 1 ? "" : "s"} (${role.allowed_tools.slice(0, 4).join(", ")}${n > 4 ? "…" : ""})`;
      } else {
        const n = allTools.length;
        els.editToolsPresetLabel.textContent = n
          ? `Snapshot current tools (${n} tools, frozen)`
          : "Snapshot current tools";
      }
    }
  }

  function renderEditToolPicker(preselected) {
    if (!els.editToolPicker) return;
    const role = selectedEditRole();
    const selected = new Set(preselected || (role.allowed_tools && role.allowed_tools.length
      ? role.allowed_tools
      : (state.hireOptions.tools || []).map((tool) => tool.name)));
    const groups = new Map();
    (state.hireOptions.tools || []).forEach((tool) => {
      const group = tool.group || "core";
      if (!groups.has(group)) groups.set(group, []);
      groups.get(group).push(tool);
    });
    const ordered = [...groups.entries()].sort((left, right) => {
      const leftSel = left[1].some((tool) => selected.has(tool.name));
      const rightSel = right[1].some((tool) => selected.has(tool.name));
      if (leftSel !== rightSel) return leftSel ? -1 : 1;
      return 0;
    });
    els.editToolPicker.innerHTML = "";
    const meta = document.createElement("div");
    meta.className = "tool-picker-meta";
    els.editToolPicker.appendChild(meta);
    const updateMeta = () => {
      const boxes = els.editToolPicker.querySelectorAll('input[type="checkbox"]');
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
      els.editToolPicker.appendChild(wrap);
    });
    updateMeta();
  }

  function syncEditToolPicker() {
    const selected = document.querySelector('input[name="edit-tools"]:checked');
    const choose = selected && selected.value === "choose";
    if (els.editToolPicker) els.editToolPicker.hidden = !choose;
  }

  function syncEditTerminal() {
    const deploy = document.querySelector('input[name="edit-deploy"]:checked');
    const useTerminal = deploy && deploy.value === "terminal";
    if (els.editTerminal) {
      els.editTerminal.disabled = !useTerminal;
      els.editTerminal.hidden = !useTerminal;
    }
  }

  function fillEditSelects() {
    if (els.editProfile) {
      const current = els.editProfile.value;
      els.editProfile.innerHTML = "";
      (state.hireOptions.roles || []).forEach((role) => {
        const option = document.createElement("option");
        option.value = role.id || "";
        option.textContent = role.title || role.name || "General Agent";
        els.editProfile.appendChild(option);
      });
      if ([...els.editProfile.options].some((option) => option.value === current)) {
        els.editProfile.value = current;
      }
    }
    if (els.editModel) {
      const current = els.editModel.value;
      els.editModel.innerHTML = "";
      const def = document.createElement("option");
      def.value = "";
      def.textContent = "Backend default";
      els.editModel.appendChild(def);
      (state.hireOptions.models || []).forEach((model) => {
        const option = document.createElement("option");
        option.value = model.id;
        option.textContent = model.provider ? `${model.id} (${model.provider})` : model.id;
        els.editModel.appendChild(option);
      });
      if ([...els.editModel.options].some((option) => option.value === current)) {
        els.editModel.value = current;
      }
    }
  }

  async function openEditForm(agentId) {
    try {
      if (!state.hireOptions.tools || !state.hireOptions.tools.length) {
        await loadHireOptions();
      }
      const data = await json(`/api/agents/${encodeURIComponent(agentId)}/settings`);
      const agent = data.agent;
      if (!agent || !agent.can_edit) {
        appendSystem(agent && !agent.can_edit ? "This agent cannot be edited." : "Could not load agent settings.");
        return;
      }
      state.editingAgentId = agent.id;
      if (els.hireForm) els.hireForm.hidden = true;
      fillEditSelects();
      if (els.editIdLine) els.editIdLine.textContent = `Agent id: ${agent.id}`;
      if (els.editName) els.editName.value = agent.name || agent.id;
      if (els.editProfile) els.editProfile.value = agent.profile || "";
      if (els.editPrompt) els.editPrompt.value = agent.prompt || "";
      if (els.editModel) els.editModel.value = agent.base_model || "";
      const toolMode = agent.tool_mode === "inherit" ? "inherit" : (agent.tool_mode === "choose" ? "choose" : "preset");
      const toolRadio = document.querySelector(`input[name="edit-tools"][value="${toolMode}"]`);
      if (toolRadio) toolRadio.checked = true;
      const deployed = Boolean(agent.deployment_terminal);
      const deployRadio = document.querySelector(`input[name="edit-deploy"][value="${deployed ? "terminal" : "none"}"]`);
      if (deployRadio) deployRadio.checked = true;
      if (els.editTerminal) {
        const current = agent.deployment_terminal || "";
        els.editTerminal.innerHTML = "";
        const placeholder = document.createElement("option");
        placeholder.value = "";
        placeholder.textContent = "Select a terminal";
        els.editTerminal.appendChild(placeholder);
        const home = state.hireOptions.home_terminal || "term0";
        (state.hireOptions.terminals || state.terminals || []).forEach((term) => {
          const option = document.createElement("option");
          const name = term.name || term;
          option.value = name;
          const bits = [name];
          if (name === home) bits.push("home");
          if (term.alive === false) bits.push("not live");
          if (term.stationed_agent_id && term.stationed_agent_id !== agent.id) bits.push(`occupied by ${term.stationed_agent_id}`);
          if (term.stationed_agent_id === agent.id) bits.push("current station");
          option.textContent = bits.join(" · ");
          const available = term.available !== undefined
            ? (term.available || term.stationed_agent_id === agent.id)
            : (term.alive !== false && (!term.stationed_agent_id || term.stationed_agent_id === agent.id));
          option.disabled = !available && name !== current;
          els.editTerminal.appendChild(option);
        });
        els.editTerminal.value = current;
      }
      if (els.editDeployFields) els.editDeployFields.hidden = !agent.can_deploy && !agent.can_undeploy && agent.role === "primary";
      updateEditProfileSummary();
      renderEditToolPicker(agent.tools || []);
      syncEditToolPicker();
      syncEditTerminal();
      setOpen("team");
      setHiringMode(true, "Edit teammate");
      toggleForm(els.editForm, true);
    } catch (error) {
      appendSystem(error.message || "Could not open agent settings.");
    }
  }

  async function submitEdit(event) {
    event.preventDefault();
    const id = state.editingAgentId;
    if (!id) return;
    const toolMode = (document.querySelector('input[name="edit-tools"]:checked') || {}).value || "preset";
    let tools = toolMode;
    if (toolMode === "choose") {
      tools = Array.from(els.editToolPicker.querySelectorAll('input[type="checkbox"]:checked')).map((box) => box.value);
    }
    const deploy = (document.querySelector('input[name="edit-deploy"]:checked') || {}).value || "none";
    const terminal = els.editTerminal ? els.editTerminal.value : "";
    try {
      await json("/api/agents/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          id,
          name: els.editName ? els.editName.value.trim() : "",
          profile: els.editProfile ? els.editProfile.value : "",
          prompt: els.editPrompt ? els.editPrompt.value : "",
          tools,
          model: els.editModel ? els.editModel.value : "",
        }),
      });
      const settings = await json(`/api/agents/${encodeURIComponent(id)}/settings`).catch(() => null);
      const canStation = settings && settings.agent && (settings.agent.can_deploy || settings.agent.can_undeploy);
      const currentDeploy = settings && settings.agent && settings.agent.deployment_terminal;
      if (canStation) {
        if (deploy === "none" && currentDeploy) {
          await json("/api/station", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id, undeploy: true }),
          });
        } else if (deploy === "terminal" && terminal && terminal !== currentDeploy) {
          await json("/api/station", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id, terminal }),
          });
        }
      }
      setHiringMode(false);
      toggleForm(els.editForm, false);
      await loadRoster();
      if (state.hireOptions) await loadHireOptions().catch(() => {});
      renderAll();
    } catch (error) {
      appendSystem(error.message || "Could not save those settings.");
    }
  }

  document.querySelectorAll('input[name="theme"]').forEach((input) => {
    input.addEventListener("change", () => {
      if (input.checked) saveTheme(input.value);
    });
  });
  if (els.messagesSeen) els.messagesSeen.addEventListener("click", () => actMessage("seen"));
  if (els.messagesClear) els.messagesClear.addEventListener("click", () => actMessage("clear"));
  if (els.sessionEditSave) els.sessionEditSave.addEventListener("click", saveSessionMembers);
  if (els.sessionEditCancel) els.sessionEditCancel.addEventListener("click", () => {
    if (els.sessionEdit) els.sessionEdit.hidden = true;
  });
  if (els.editCancel) els.editCancel.addEventListener("click", () => {
    setHiringMode(false);
    toggleForm(els.editForm, false);
  });
  if (els.editForm) els.editForm.addEventListener("submit", submitEdit);
  if (els.editProfile) {
    els.editProfile.addEventListener("change", () => {
      updateEditProfileSummary();
      renderEditToolPicker();
      syncEditToolPicker();
    });
  }
  document.querySelectorAll('input[name="edit-tools"]').forEach((input) => {
    input.addEventListener("change", () => {
      if (input.value === "choose") renderEditToolPicker();
      syncEditToolPicker();
    });
  });
  document.querySelectorAll('input[name="edit-deploy"]').forEach((input) => {
    input.addEventListener("change", syncEditTerminal);
  });


  start();
})();
