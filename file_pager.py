"""Paged file reading: a cursor, a stable page table, and eviction on turn.

Why this exists
---------------
Measured on a six-agent review batch (2026-08-28): 107 of 206 tool calls were
`fs.read`, one child read a 9624-line file 20 times through 120-line windows and
revisited the same lines three times, and the reading — not the thinking — is
what made the review take seventeen minutes. The context was never the
constraint: the thread held every earlier read in full (usable budget 180k
tokens, threads peaked near 55k), so this was not amnesia. Nothing in the stack
had an opinion about reading, and nothing could even observe it.

The model here is a paged document, not a byte range:

* `read(path)` with no window starts at page 1 and reports `page 1/N`.
* `read(path, page="next")` turns the page. The page being left is dropped from
  the context the model is sent, and replaced by a stub: the line range plus a
  DETERMINISTIC index of what was defined in it, plus the model's own `note` if
  it wrote one. So one file costs one page of context no matter how big it is.
* `read(path, offset=..., limit=...)` is unchanged and does NOT page: checking
  thirty lines around a grep hit is the right call and stays cheap. It does not
  move the cursor and is never evicted by this module.

Two rules keep the abstraction honest:

* The page table is computed ONCE per (path, file version) and cached, so
  "page 3" means the same lines for the whole session and across the agents
  that share the file. Editing the file changes its fingerprint, which drops
  the table and the cursor rather than silently renumbering.
* The index in a stub is generated from the source (ast for Python, patterns
  for TS/JS, headings for Markdown) and never from the model. A summary the
  model declined to write, or wrote badly, must not be able to cost a later
  `edit` its anchor.

State lives in the agent's own `state` dict (persisted with the session, so a
resumed session keeps its place); the projection that applies eviction to the
outgoing request lives in agent_loop.
"""
from __future__ import annotations

import ast
import bisect
import os
import re
import threading
from typing import Optional

#: Page sizing. A page is the budget tree's `read_page` share of the thread
#: budget (agent_loop publishes it as `_ctx_page_chars`), frozen with the table
#: when the file is first opened: page numbers must not move under a session
#: that is quoting them. Turning a page frees the previous one, so a big page
#: never accumulates. There is no ceiling of its own — the share is the bound.
#: The default only applies when no loop published a size (tests, tools
#: called outside a turn).
PAGE_DEFAULT_CHARS = 24_000

#: Boundaries are nudged onto a structural line so a page does not end halfway
#: through a function — a page cut mid-body produces a stub that describes half
#: a thing. Bounded so the nudge can never distort page sizes.
BOUNDARY_SEARCH_RATIO = 0.15

#: Pages the model may hold open beyond the current one (the file it is editing
#: while reading somewhere else). Small on purpose: pinning everything is the
#: behaviour this module exists to stop.
MAX_PINS = 2

#: Index entries kept in one stub. A stub is a pointer, not a second copy.
MAX_INDEX_ENTRIES = 24

#: Deliveries of one page before the result says so out loud. Mirrors
#: context_policy/policy.json -> file_read_retention.repeat_stop.
REPEAT_STOP = 6

#: Files tracked per agent (policy: file_read_retention.max_cached_files).
MAX_TRACKED_FILES = 64

#: Delivered bodies, keyed by (path, fingerprint, page, GEOMETRY). Process-local
#: and deliberately NOT part of the agent's persisted state: it is a cache, and
#: a cache in the resume file is just a bigger resume file. Serving a re-read
#: from here is Helpwow's `tryServeCachedView` (AutonomousKernel.ts): it saves
#: the disk round-trip and, more importantly, guarantees that one page number
#: never yields two different bodies inside a turn.
#:
#: The geometry is load-bearing and was missing until 2026-09-07. A page number
#: is NOT a property of the file: the page table is built per agent, from the
#: context headroom that agent had when it first opened the file
#: (`page_chars_for`), and frozen there. Measured on agent_loop.py: with 60k of
#: headroom "page 2" is lines 255-807, with 400k it is lines 2540-5269. Keyed on
#: the page number alone, a second agent was served the FIRST agent's bytes
#: under its own line numbers — and those numbers are what a later `edit`
#: anchors on. The key now carries the line span (plus the two render options
#: that also change the bytes), so two agents with different page tables simply
#: miss each other's entries instead of colliding.
_BODY_CACHE: "dict[tuple, dict]" = {}
_BODY_CACHE_LOCK = threading.Lock()
MAX_CACHED_BODY_CHARS = 200_000
MAX_CACHED_BODIES = 24


def _body_key(path: str, fp: tuple, page: int, geometry) -> tuple:
    return (path, tuple(fp), int(page), tuple(geometry or ()))


def cache_body(path: str, fp: tuple, page: int, payload: dict,
               geometry=()) -> None:
    """Remember one delivered page (body plus the counts that describe it).

    `geometry` identifies what the body actually IS — the line span and the
    render options that produced it — so a page number cached by one agent
    cannot be read back by an agent whose page table says something else.
    """
    body = (payload or {}).get("body") or ""
    if not body or len(body) > MAX_CACHED_BODY_CHARS:
        return
    with _BODY_CACHE_LOCK:
        _BODY_CACHE[_body_key(path, fp, page, geometry)] = dict(payload)
        while len(_BODY_CACHE) > MAX_CACHED_BODIES:
            _BODY_CACHE.pop(next(iter(_BODY_CACHE)), None)


def cached_body(path: str, fp: tuple, page: int, geometry=()) -> dict:
    """Exactly what was last delivered for this page of this file version.

    Empty when nothing was cached for this exact geometry — a miss costs one
    disk read, while a false hit costs the caller its line numbers.
    """
    with _BODY_CACHE_LOCK:
        hit = _BODY_CACHE.get(_body_key(path, fp, page, geometry))
        return dict(hit) if hit else {}


# ── File identity ──────────────────────────────────────────────────────────

def fingerprint(path: str) -> tuple:
    """(size, mtime_ns) — cheap, and changes on every write we care about."""
    try:
        st = os.stat(path)
        return (int(st.st_size), int(st.st_mtime_ns))
    except OSError:
        return (0, 0)


# ── Page table ─────────────────────────────────────────────────────────────

_PY_BOUNDARY = re.compile(r"^(?:@|def |class |async def )")
_TS_BOUNDARY = re.compile(
    r"^(?:export |function |class |interface |type |const |async function )")
_MD_BOUNDARY = re.compile(r"^#{1,3} ")

_PY_BOUNDARY_B = re.compile(rb"^(?:@|def |class |async def )")
_TS_BOUNDARY_B = re.compile(
    rb"^(?:export |function |class |interface |type |const |async function )")
_MD_BOUNDARY_B = re.compile(rb"^#{1,3} ")


def _boundary_re(path: str):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".py":
        return _PY_BOUNDARY
    if ext in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"):
        return _TS_BOUNDARY
    if ext in (".md", ".markdown"):
        return _MD_BOUNDARY
    return None


def _boundary_re_bytes(path: str):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".py":
        return _PY_BOUNDARY_B
    if ext in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"):
        return _TS_BOUNDARY_B
    if ext in (".md", ".markdown"):
        return _MD_BOUNDARY_B
    return None


def page_chars_for(page_chars: int) -> int:
    """Characters one page may hold: the published share, or the default."""
    return int(page_chars) if page_chars and page_chars > 0 else PAGE_DEFAULT_CHARS


def build_page_table(path: str, page_chars: int) -> list:
    """Split a file into [start_line, end_line] pages (1-based, inclusive).

    Deterministic for a given (file content, page_chars): the same inputs give
    byte-identical pages, which is what lets a page number be quoted later.
    """
    # One binary pass collects both the per-line widths and the structural
    # boundary lines. This used to open the file twice -- once in binary for
    # widths, once decoded for boundaries -- doubling the read on every
    # first open of a large file. The boundary patterns are pure ASCII, so
    # matching them against raw bytes gives the same lines.
    boundary_b = _boundary_re_bytes(path)
    widths: list = []
    starts: list = []
    try:
        with open(path, "rb") as fh:
            for raw in fh:
                widths.append(len(raw))
                if boundary_b is not None and boundary_b.match(raw):
                    starts.append(len(widths))
    except OSError:
        return []
    total = len(widths)
    if total == 0:
        return []

    start_set = set(starts)

    pages: list = []
    line = 1
    while line <= total:
        used = 0
        end = line - 1
        while end < total and used + widths[end] <= page_chars:
            used += widths[end]
            end += 1
        if end < line:                      # one line wider than a whole page
            end = line
        if end < total and start_set:
            # Nudge the cut onto the nearest structural line, forward first so
            # a page ends just before a definition rather than inside it.
            span = max(1, int((end - line + 1) * BOUNDARY_SEARCH_RATIO))
            best = None
            for candidate in range(end + 1, min(total, end + span) + 2):
                if candidate in start_set:
                    best = candidate - 1
                    break
            if best is None:
                for candidate in range(end, max(line, end - span) - 1, -1):
                    if candidate in start_set:
                        best = candidate - 1
                        break
            if best is not None and best >= line:
                end = best
        pages.append([line, min(end, total)])
        line = min(end, total) + 1
    return pages


def page_of_line(pages: list, line: int) -> int:
    """1-based page holding `line` (clamped)."""
    for i, (start, end) in enumerate(pages, 1):
        if start <= line <= end:
            return i
    return len(pages) or 1


# ── Deterministic index ────────────────────────────────────────────────────

_TS_INDEX = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?"
    r"(?:(?:async\s+)?function\s+(?P<fn>\w+)"
    r"|class\s+(?P<cls>\w+)"
    r"|interface\s+(?P<iface>\w+)"
    r"|type\s+(?P<type>\w+)\s*="
    r"|(?:const|let)\s+(?P<const>\w+)\s*[:=][^=])")


#: Parsed Python symbol index per (path, fingerprint): the full sorted
#: [(lineno, entry), ...] list, so a page turn slices it with bisect
#: instead of re-reading and re-parsing the whole file for every stub.
#: Bounded like the body cache; a stale entry is keyed out by the
#: fingerprint, never served for a changed file.
_PY_INDEX_CACHE: "dict[tuple, list]" = {}
_PY_INDEX_CACHE_LOCK = threading.Lock()
MAX_PY_INDEX_FILES = 32


def _py_symbol_index(path: str, text: Optional[str] = None) -> list:
    """Every def/class in the file as sorted (lineno, entry) pairs.

    Only statement nodes are visited: definitions live in statement
    bodies, so descending into every expression subtree (the old
    ast.walk) bought nothing but traversal cost on large files.
    """
    key = (path, fingerprint(path))
    with _PY_INDEX_CACHE_LOCK:
        hit = _PY_INDEX_CACHE.get(key)
        if hit is not None:
            return hit
    if text is None:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            return []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    entries: list = []
    stack = [tree]
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            line = int(getattr(node, "lineno", 0) or 0)
            kind = "class" if isinstance(node, ast.ClassDef) else "def"
            entries.append((line, f"{kind} {node.name} {line}"))
        stack.extend(child for child in ast.iter_child_nodes(node)
                     if isinstance(child, ast.stmt))
    entries.sort()
    with _PY_INDEX_CACHE_LOCK:
        _PY_INDEX_CACHE[key] = entries
        while len(_PY_INDEX_CACHE) > MAX_PY_INDEX_FILES:
            _PY_INDEX_CACHE.pop(next(iter(_PY_INDEX_CACHE)), None)
    return entries


def index_entries(path: str, start: int, end: int) -> list:
    """What this line range DEFINES, as "kind name line" strings.

    Generated from the source, never from the model: a stub whose index came
    from a summary would let a skipped or lazy summary cost a later edit its
    anchor.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext == ".py":
        index = _py_symbol_index(path)
        lo = bisect.bisect_left(index, (start, ""))
        hi = bisect.bisect_right(index, (end, "\U0010ffff"))
        return [e for _, e in index[lo:hi][:MAX_INDEX_ENTRIES]]
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return []
    entries: list = []
    lines = text.splitlines()
    for no in range(start, min(end, len(lines)) + 1):
        line = lines[no - 1]
        if ext in (".md", ".markdown"):
            if _MD_BOUNDARY.match(line):
                entries.append((no, f"{line.strip()[:60]} {no}"))
            continue
        m = _TS_INDEX.match(line)
        if m:
            name = next(v for v in m.groupdict().values() if v)
            kind = next(k for k, v in m.groupdict().items() if v)
            entries.append((no, f"{kind} {name} {no}"))
    return [e for _, e in entries[:MAX_INDEX_ENTRIES]]


def render_stub(path: str, page: int, pages_total: int,
                start: int, end: int, index: list, note: str = "") -> str:
    """The ~150 characters that stand in for an evicted page."""
    name = os.path.basename(path) or path
    head = (f"[{name} page {page}/{pages_total} - lines {start}-{end} - "
            f"dropped from context; re-read with page={page}]")
    parts = [head]
    if index:
        parts.append("index: " + " | ".join(index))
    note = " ".join(str(note or "").split())
    if note:
        parts.append("note: " + note[:600])
    return "\n".join(parts)


# ── Per-agent cursor state (lives in the agent's own `state` dict) ──────────

def _store(state: dict) -> dict:
    store = state.get("_pager")
    if not isinstance(store, dict):
        store = {}
        state["_pager"] = store
    return store


def _trim(store: dict) -> None:
    if len(store) <= MAX_TRACKED_FILES:
        return
    for key in sorted(store, key=lambda k: store[k].get("seq", 0))[
            :len(store) - MAX_TRACKED_FILES]:
        store.pop(key, None)


def get_file_state(state: dict, path: str, fp: tuple,
                   page_chars: int, seq: float) -> dict:
    """This agent's record for one file, rebuilt when the file changed.

    The page table is frozen on creation: page numbers must not move under a
    session that is quoting them.
    """
    store = _store(state)
    entry = store.get(path)
    if entry is not None and tuple(entry.get("fp") or ()) == tuple(fp):
        entry["seq"] = seq
        return entry
    changed = entry is not None
    size = page_chars_for(page_chars)
    entry = {
        "fp": list(fp),
        # Kept with the table: the reader's byte allowance for a page has to
        # follow the size the table was built with, not a separate constant.
        "page_chars": size,
        "pages": build_page_table(path, size),
        "page": 0,             # 0 = never opened
        "pins": [],
        "reads": {},
        "stubs": {},
        "seq": seq,
        "repaged": changed,    # reported once, so a shifted page number is not
                               # discovered by the model as a wrong answer
    }
    store[path] = entry
    _trim(store)
    return entry


def resolve_page(entry: dict, requested) -> int:
    """Map `page` ("next" / "prev" / N / None) onto a real page number."""
    total = len(entry.get("pages") or [])
    if total == 0:
        return 1
    current = int(entry.get("page") or 0)
    if requested is None or requested == "":
        return current or 1
    if isinstance(requested, str):
        token = requested.strip().lower()
        if token in ("next", "+1", "forward"):
            return min(total, (current or 0) + 1)
        if token in ("prev", "previous", "-1", "back"):
            return max(1, (current or 2) - 1)
        if token in ("first", "start"):
            return 1
        if token in ("last", "end"):
            return total
        if token.isdigit():
            return max(1, min(total, int(token)))
        return current or 1
    try:
        return max(1, min(total, int(requested)))
    except (TypeError, ValueError):
        return current or 1


def note_page_delivered(entry: dict, path: str, page: int) -> int:
    """Record a delivery; returns how many times this page has been served."""
    reads = entry.setdefault("reads", {})
    key = str(page)
    reads[key] = int(reads.get(key, 0)) + 1
    entry["page"] = page
    pages = entry.get("pages") or []
    if pages and 1 <= page <= len(pages) and not entry.get("stubs", {}).get(key):
        span = pages[page - 1]
        entry.setdefault("stubs", {})[key] = render_stub(
            path, page, len(pages), span[0], span[1],
            index_entries(path, span[0], span[1]))
    return reads[key]


def attach_note(entry: dict, path: str, page: int, note: str) -> bool:
    """Attach the model's summary to a page's stub. Returns True if stored."""
    if not note or not str(note).strip():
        return False
    pages = entry.get("pages") or []
    if not (1 <= page <= len(pages)):
        return False
    span = pages[page - 1]
    entry.setdefault("stubs", {})[str(page)] = render_stub(
        path, page, len(pages), span[0], span[1],
        index_entries(path, span[0], span[1]), note)
    return True


def set_pin(entry: dict, page: int, pinned: bool) -> Optional[int]:
    """Pin/unpin a page. Returns the page dropped when the pin budget is full."""
    pins = [int(p) for p in entry.setdefault("pins", []) if int(p) != page]
    dropped = None
    if pinned:
        pins.append(int(page))
        while len(pins) > MAX_PINS:
            dropped = pins.pop(0)
    entry["pins"] = pins
    return dropped


def live_pages(state: dict, path: str) -> set:
    """Pages that must survive the projection: the cursor page plus pins."""
    entry = _store(state).get(path)
    if not entry:
        return set()
    keep = {int(entry.get("page") or 0)}
    keep.update(int(p) for p in entry.get("pins") or [])
    return {p for p in keep if p > 0}


def stub_for(state: dict, path: str, page: int) -> str:
    entry = _store(state).get(path)
    if not entry:
        return ""
    return str((entry.get("stubs") or {}).get(str(page)) or "")


# ── Visible-range ledger (what the model can still SEE) ────────────────────
#
# Helpwow (toolRuntimeState.ts) refuses a read whose range it has already
# served. That is the right instinct and it has one blind spot: the gate knows
# what was READ, not what is still in the context. After its compaction trims
# an old `cat` result, the model is told "already fully read" about content it
# can no longer see, and every read of that file stays blocked for the rest of
# the run (AutonomousKernel.ts:2799 runs the gate BEFORE the cache that was
# meant to back it up).
#
# Here the projection that evicts pages already knows exactly which reads
# survive into the outgoing request, so the block can be conditioned on it:
# refuse only what the model can still read off its own transcript, and always
# allow re-fetching what was dropped.

def merge_ranges(ranges: list) -> list:
    out: list = []
    for start, end in sorted(tuple(r) for r in ranges):
        if out and start <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return [list(r) for r in out]


def covered(ranges: list, start: int, end: int) -> bool:
    """Is [start, end] entirely inside `ranges`?"""
    for a, b in ranges:
        if a <= start and end <= b:
            return True
    return False


def visible_ranges(state: dict, path: str) -> list:
    store = state.get("_visible_reads")
    if not isinstance(store, dict):
        return []
    ranges = [list(r) for r in (store.get(path) or [])]
    if not ranges:
        return []
    # A line range describes lines of ONE version of the file. When the file is
    # rewritten under us — a peer session, a git checkout, a codegen step — the
    # bytes the model holds are no longer the bytes on disk, and declining the
    # read strands it on content that does not exist any more while telling it
    # the opposite ("re-reading them returns the same bytes"). The fingerprint
    # travels with the read that produced the range (tools._bi_fs_read puts it
    # on `_read_ref`), so a mismatch means "not what you hold": serve the read.
    # No recorded fingerprint means a ref written before this existed; fall back
    # to the range alone rather than disabling the gate for a whole session.
    fps = state.get("_visible_reads_fp")
    if isinstance(fps, dict):
        recorded = fps.get(path)
        if recorded and tuple(recorded) != fingerprint(path):
            return []
    return ranges


def mark_edited(state: dict, path: str) -> None:
    """Record that our own tools changed this file.

    Coverage is cleared for the same reason Helpwow clears it: after an edit the
    line numbers have moved, so an old range must never block a fresh read.
    """
    entry = _store(state).get(path)
    if entry is not None:
        entry["edited"] = True


def stale_files(state: dict) -> list:
    store = state.get("_pager")
    if not isinstance(store, dict):
        return []
    return sorted(p for p, e in store.items()
                  if isinstance(e, dict) and e.get("edited"))


# ── Hand-rolled paging ─────────────────────────────────────────────────────
#
# Measured in a live session on 2026-08-28, hours after paging shipped: 49 of
# 61 reads were still hand-rolled windows, and on one file 5 of 6 consecutive
# windows started exactly where the previous one ended. A window that resumes
# where the last one stopped is not a targeted look at anything — it is a page
# turn the caller is doing by hand, one model round trip at a time, and it is
# the one read pattern that can be told apart from a legitimate targeted read
# without guessing.
#
# This reports; it does not refuse. A refusal here would land on the one case
# where the caller is right and we are wrong (a genuine sequential scan), and
# the cost of being wrong is that the file cannot be read at all.
WALK_TOLERANCE_LINES = 5
WALK_NOTICE_AFTER = 2


def note_window(state: dict, path: str, start: int, end: int) -> int:
    """Record a windowed read; return how many consecutive walk steps it makes.

    0 = not a walk. 1 = it resumed where the last window ended. N = the Nth
    step of a walk down the same file.

    Kept in its OWN store, not in the page table. Writing it into `_pager` put
    an entry there with no `fp` and no `pages`, which made the next paged read
    of that file look like a rebuild: `get_file_state` found a mismatched
    fingerprint, set `repaged`, and the reader was told "file changed since it
    was last read: pages recomputed" about a file nobody had touched. The walk
    streak also died in that rebuild, so the one read pattern this is here to
    notice went unnoticed as soon as the caller mixed the two modes.
    """
    store = state.get("_pager_walk")
    if not isinstance(store, dict):
        store = {}
        state["_pager_walk"] = store
    entry = store.pop(path, None) or {}      # re-inserted below, so the dict
    store[path] = entry                      # doubles as an LRU by key order
    last = entry.get("last_window")
    streak = int(entry.get("walk_streak") or 0)
    if last and abs(int(last[1]) + 1 - start) <= WALK_TOLERANCE_LINES:
        streak += 1
    else:
        streak = 0
    entry["last_window"] = [start, end]
    entry["walk_streak"] = streak
    # Bounded like the page table: a walk record is two integers, but a session
    # that touches thousands of files should not carry all of them forever.
    while len(store) > MAX_TRACKED_FILES:
        store.pop(next(iter(store)), None)
    return streak


def walk_notice(path: str, start: int, streak: int, page_chars: int,
                state: Optional[dict] = None) -> str:
    """What to tell a caller that is turning pages by hand."""
    if streak < WALK_NOTICE_AFTER:
        return ""
    pages = None
    if isinstance(state, dict):
        # Reuse the table this agent already built for the file when it is
        # still the table for the current version and page size; rebuilding
        # it here would re-read the whole file just to word a notice.
        entry = (state.get("_pager") or {}).get(path)
        if (isinstance(entry, dict) and entry.get("pages")
                and tuple(entry.get("fp") or ()) == tuple(fingerprint(path))
                and int(entry.get("page_chars") or 0)
                == page_chars_for(page_chars)):
            pages = entry["pages"]
    if pages is None:
        pages = build_page_table(path, page_chars_for(page_chars))
    if not pages:
        return ""
    page = page_of_line(pages, start)
    return (f"these are hand-rolled pages: {streak + 1} windows in a row have "
            f"resumed where the last one ended. read(path, page={page}) covers "
            f"lines {pages[page - 1][0]}-{pages[page - 1][1]} in one call "
            f"({len(pages)} pages total), and turning a page frees the previous "
            f"one from your context")
