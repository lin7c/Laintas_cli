"""Private file rules for model/tool access, with owner-only local management.

Rules combine monotonically across ancestors and resolve both lexical and real
paths. This is an application boundary, not an OS sandbox. Native execution is
disabled while custom rules exist rather than relying on shell-string matching.
"""
from __future__ import annotations

import functools
import json
import os
import time
from pathlib import Path

import file_lock
from json_store import save_json_atomic


class PrivateFileError(PermissionError):
    pass


_SYSTEM_SECRET_NAMES = frozenset({
    'password-vault',
    'session.json',
    'model_keys.json',
    'cookies.json',
    'identities',
    'app-state',
    'config.json',
    'backends.json',
    'policy.json',
    'trust.json',
    'history',
    'sessions',
    'training',
})

_SCAN_PRUNE_DIRS = frozenset({
    '.git', '.hg', '.svn', '.laintas', 'node_modules', 'venv', '.venv',
    '__pycache__', 'dist', 'build', '.next', '.nuxt', '.pytest_cache',
    '.mypy_cache', '.ruff_cache', 'target', 'coverage',
})

_SENSITIVE_EXACT_NAMES = frozenset({
    '.env', '.npmrc', '.pypirc', '.netrc', '.pgpass', '.htpasswd',
    'id_rsa', 'id_ed25519', 'id_ecdsa', 'id_dsa',
    'credentials.json', 'secrets.json', 'secrets.yaml', 'secrets.yml',
    'secrets.toml', 'secrets.txt',
})

_SENSITIVE_EXTENSIONS = ('.pem', '.key', '.p12', '.pfx', '.jks', '.kdbx')
_ENV_SAFE_SUFFIXES = ('.example', '.sample', '.template', '.dist')


def _laintas_roots() -> list[Path]:
    roots: list[Path] = []
    env_home = os.environ.get('LAINTAS_HOME', '').strip()
    if env_home:
        roots.append(Path(os.path.abspath(os.path.expanduser(env_home))))
    default_home = Path.home() / '.laintas'
    if not any(canonical(r) == canonical(default_home) for r in roots):
        roots.append(default_home)
    return roots


def store_path() -> Path:
    return _laintas_roots()[0] / 'private-files.json'


def _lock_path() -> Path:
    sp = store_path()
    return sp.with_name(f'.{sp.name}.lock')


def canonical(path, cwd=None):
    raw = os.path.expanduser(str(path))
    base = os.path.expanduser(str(cwd)) if cwd else os.getcwd()
    return os.path.normcase(os.path.abspath(os.path.join(base, raw)))


def _under(path, parent):
    try:
        return os.path.commonpath([path, parent]) == parent
    except ValueError:
        return False


# Resolved forms of the protected locations are cached briefly. Every file
# tool, hook, policy check and event consults these, and recomputing a dozen
# realpath() calls (plus a JSON read) per directory entry made a repository
# walk issue hundreds of thousands of syscalls. The target path itself is
# always resolved live, so a symlink pointing INTO a protected location is
# still caught immediately; only a protected location that is itself swapped
# for a symlink is picked up after at most _RESOLVE_TTL seconds.
_RESOLVE_TTL = 1.0
_protected_cache: tuple | None = None   # (key, expires, direct_bases, account_bases)
_rules_cache: tuple | None = None       # (key, rules, resolved_pairs, expires)


def _protected_bases():
    global _protected_cache
    roots = _laintas_roots()
    key = (str(store_path()), tuple(str(r) for r in roots))
    now = time.monotonic()
    cached = _protected_cache
    if cached is not None and cached[0] == key and cached[1] > now:
        return cached[2], cached[3]
    direct: list[str] = [str(store_path())]
    account_roots: list[str] = []
    for root in roots:
        for name in _SYSTEM_SECRET_NAMES:
            direct.append(str(root / name))
        account_roots.append(str(root / 'accounts'))
    direct_bases = tuple(
        (canonical(p), canonical(os.path.realpath(p))) for p in direct)
    account_bases = tuple(
        (canonical(a), canonical(os.path.realpath(a))) for a in account_roots)
    _protected_cache = (key, now + _RESOLVE_TTL, direct_bases, account_bases)
    return direct_bases, account_bases


def invalidate_cache() -> None:
    """Drop cached rules and resolved protected paths (tests, rule edits)."""
    global _protected_cache, _rules_cache
    _protected_cache = None
    _rules_cache = None


def _is_system_protected(lexical: str, physical: str) -> bool:
    """True if target hits private-files.json, password vaults, or CLI auth/key stores."""
    direct_bases, account_bases = _protected_bases()

    for c_p, r_p in direct_bases:
        for target in (lexical, physical):
            if _under(target, c_p) or _under(target, r_p):
                return True

    # Also protect per-account credential stores under <root>/accounts/<hash>/{...}
    for pair in account_bases:
        for base in pair:
            for target in (lexical, physical):
                if not _under(target, base) or target == base:
                    continue
                rel = os.path.relpath(target, base)
                parts = Path(rel).parts
                if len(parts) >= 2 and parts[1] in _SYSTEM_SECRET_NAMES:
                    return True
    return False


def _load_rules_uncached(sp: Path) -> list:
    try:
        data = json.loads(sp.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        raise PrivateFileError('Private file settings unavailable; access denied.') from None
    if not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('rules'), list):
        raise PrivateFileError('Invalid private file settings; access denied.')
    for r in data['rules']:
        if (not isinstance(r, dict) or not isinstance(r.get('path'), str)
                or not os.path.isabs(r['path']) or canonical(r['path']) != r['path']
                or any(type(r.get(k)) is not bool for k in ('hidden', 'noRead', 'noWrite'))):
            raise PrivateFileError('Invalid private file rule; access denied.')
    return data['rules']


def _cached_rules():
    """(rules, resolved_pairs) keyed on the store file's identity.

    resolved_pairs is ((rule, (rule_path, canonical_realpath)), ...). Invalid
    or unreadable settings are never cached: they raise every time.
    """
    global _rules_cache
    sp = store_path()
    try:
        st = os.stat(sp)
        sig = (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)
    except FileNotFoundError:
        sig = None
    except OSError:
        sig = ('error',)
    key = (str(sp), sig)
    now = time.monotonic()
    cached = _rules_cache
    if cached is not None and cached[0] == key and cached[3] > now:
        return cached[1], cached[2]
    loaded = _load_rules_uncached(sp)
    pairs = tuple(
        (r, (r['path'], canonical(os.path.realpath(r['path'])))) for r in loaded)
    _rules_cache = (key, loaded, pairs, now + _RESOLVE_TTL)
    return loaded, pairs


def rules():
    # Shallow copies: callers filter/append freely and must not poison the cache.
    loaded, _pairs = _cached_rules()
    return [dict(r) for r in loaded]


def set_rule(path, *, hidden=False, noRead=False, noWrite=False):
    path = canonical(path)
    invalidate_cache()
    with file_lock.guard(_lock_path()):
        current = [r for r in rules() if r['path'] != path]
        if hidden or noRead or noWrite:
            current.append({
                'path': path,
                'hidden': bool(hidden),
                'noRead': bool(noRead),
                'noWrite': bool(noWrite),
            })
        current.sort(key=lambda r: r['path'])
        save_json_atomic(store_path(), {'version': 1, 'rules': current}, mode=0o600, account_independent=True)
    invalidate_cache()


def stale_rules() -> list[dict]:
    """Return rules whose target path no longer exists on disk."""
    return [r for r in rules() if not os.path.lexists(r['path'])]


def prune_stale() -> list[dict]:
    """Remove rules whose target path no longer exists; returns removed rules."""
    with file_lock.guard(_lock_path()):
        existing = rules()
        removed = [r for r in existing if not os.path.lexists(r['path'])]
        if not removed:
            return []
        kept = [r for r in existing if os.path.lexists(r['path'])]
        save_json_atomic(store_path(), {'version': 1, 'rules': kept}, mode=0o600, account_independent=True)
        invalidate_cache()
        return removed


def flags(path, cwd=None):
    lexical = canonical(path, cwd)
    physical = os.path.normcase(os.path.realpath(lexical))
    out = dict(hidden=False, noRead=False, noWrite=False)
    # Policy and credential storage are never exposed to model file tools.
    if _is_system_protected(lexical, physical):
        out = dict(hidden=True, noRead=True, noWrite=True)
    _loaded, pairs = _cached_rules()
    for r, parents in pairs:
        if any(_under(target, parent) for target in (lexical, physical)
               for parent in parents):
            for k in out:
                out[k] = out[k] or r[k]
    return out


def explain(path, cwd=None) -> dict:
    """Return effective permissions and which rule(s) / system guard matched."""
    lexical = canonical(path, cwd)
    physical = os.path.normcase(os.path.realpath(lexical))
    protected_sys = _is_system_protected(lexical, physical)
    out = dict(hidden=protected_sys, noRead=protected_sys, noWrite=protected_sys)
    matched: list[dict] = []
    for r in rules():
        if any(_under(target, parent) for target in (lexical, physical)
               for parent in (r['path'], canonical(os.path.realpath(r['path'])))):
            matched.append(dict(r))
            for k in out:
                out[k] = out[k] or r[k]
    return {
        'path': lexical,
        'realpath': physical,
        'exists': os.path.lexists(lexical),
        'protected_system': protected_sys,
        'flags': out,
        'allowed': {
            'visible': not out['hidden'],
            'read': not (out['hidden'] or out['noRead']),
            'write': not (out['hidden'] or out['noWrite']),
        },
        'matched_rules': matched,
    }


def _looks_sensitive(filename: str) -> str | None:
    low = filename.lower()
    if low in _SENSITIVE_EXACT_NAMES:
        return 'secret/credential file'
    if low.startswith('.env.'):
        if any(low.endswith(suf) for suf in _ENV_SAFE_SUFFIXES):
            return None
        return 'environment secrets'
    if any(low.endswith(ext) for ext in _SENSITIVE_EXTENSIONS):
        return 'private key / certificate'
    if low.startswith('service-account') and low.endswith('.json'):
        return 'service account credentials'
    if 'secret' in low and low.endswith(('.json', '.yaml', '.yml', '.toml', '.env', '.txt', '.ini')):
        return 'secret configuration'
    return None


def scan_sensitive(root=None, *, max_depth: int = 4, max_results: int = 60) -> list[dict]:
    """Find unprotected likely-sensitive files under root."""
    base = canonical(root or os.getcwd())
    if not os.path.isdir(base):
        return []
    found: list[dict] = []
    base_depth = len(Path(base).parts)
    for directory, dirs, files in os.walk(base, followlinks=False):
        depth = len(Path(directory).parts) - base_depth
        if depth >= max_depth:
            dirs[:] = []
        else:
            dirs[:] = sorted(d for d in dirs if d not in _SCAN_PRUNE_DIRS)
        for name in sorted(files):
            reason = _looks_sensitive(name)
            if not reason:
                continue
            full = canonical(os.path.join(directory, name))
            f = flags(full)
            if f['hidden'] or f['noRead']:
                continue
            found.append({
                'path': full,
                'rel': os.path.relpath(full, base),
                'reason': reason,
            })
            if len(found) >= max_results:
                return found
    return found


def allowed(path, operation='visible', cwd=None):
    f = flags(path, cwd)
    return not (f['hidden'] or operation == 'read' and f['noRead'] or operation == 'write' and f['noWrite'])


def check(path, operation='read', cwd=None, *, recursive=False):
    if not allowed(path, operation, cwd):
        raise PrivateFileError('Access denied by private file permissions.')
    if recursive:
        base = canonical(path, cwd)
        # Include non-existent protected targets to prevent renaming/deleting
        # their parent into a state that bypasses protection.
        for r in rules():
            if _under(r['path'], base) and (r['hidden'] or operation == 'write' and r['noWrite'] or operation == 'read' and r['noRead']):
                raise PrivateFileError('Recursive operation contains private files; access denied.')
        if os.path.isdir(base) and not os.path.islink(base):
            for directory, dirs, files in os.walk(base, followlinks=False):
                for name in dirs + files:
                    check(os.path.join(directory, name), operation)


def execution_error():
    try:
        if not _cached_rules()[0]:
            return None
    except PrivateFileError:
        pass
    return 'Private files are enabled. Native execution needs an isolated runtime; use protected file tools.'


def public_path(path):
    """Suppress hidden locations in automatically generated model context."""
    try:
        return str(path) if allowed(path, 'visible') else '[unavailable]'
    except PrivateFileError:
        return '[unavailable]'


_WRITE_TOOLS = frozenset({
    'fs.write', 'fs.edit', 'fs.multi_edit', 'fs.delete',
    'retask.create', 'retask.update', 'browser.screenshot',
})


def check_tool(name, params, cwd=None, *, external=False):
    if external or name.startswith(('shell.', 'terminal.', 'session.', 'git.', 'snapshot.', 'browser.', 'app.')):
        error = execution_error()
        if error:
            raise PrivateFileError(error)
    if name == 'fs.diff' and params.get('path') and not params.get('a'):
        error = execution_error()
        if error:
            raise PrivateFileError(error)
    write = name in _WRITE_TOOLS
    # The storage tools moved to the Storage MCP bridge and are named
    # mcp.storage.* now; they carry the same local paths and must answer
    # to exactly the same checks as their storage.* predecessors.
    storage_name = name[4:] if name.startswith('mcp.storage.') else name
    if storage_name.startswith('storage.'):
        # Storage paths are remote names, not host filesystem paths.
        if storage_name == 'storage.put' and params.get('local_path'):
            check(params['local_path'], 'read', cwd)
        elif storage_name == 'storage.get':
            remote_name = os.path.basename(str(params.get('path') or '').strip())
            local_target = params.get('local_path') or remote_name
            if isinstance(local_target, str) and local_target:
                target_path = canonical(local_target, cwd)
                if os.path.isdir(target_path) and remote_name:
                    target_path = canonical(os.path.join(target_path, remote_name), cwd)
                check(target_path, 'write', cwd)
        return
    if name == 'file_push':
        paths = params.get('paths') or []
        if isinstance(paths, str):
            paths = [paths]
        for path in paths:
            if isinstance(path, str):
                check(path, 'read', cwd, recursive=True)
    # Tools that default to cwd when `path` is omitted must still check cwd.
    if name in ('fs.ls', 'fs.grep', 'fs.glob') and not params.get('path'):
        check(cwd or os.getcwd(), 'read', cwd)
    elif name in ('retask.create', 'retask.update', 'retask.read') and not params.get('path'):
        check(cwd or os.getcwd(), 'write' if write else 'read', cwd)
    for key in ('path', 'a', 'b', 'file', 'file_path', 'output_path', 'image_path'):
        path = params.get(key)
        if isinstance(path, str) and path:
            operation = 'write' if write or key == 'output_path' else 'read'
            check(path, operation, cwd, recursive=name == 'fs.delete')
            # Existing write/edit tools return old-content diffs. Prevent a
            # noRead file from leaking through that write response.
            if write and name not in ('fs.delete', 'browser.screenshot') and os.path.exists(canonical(path, cwd)):
                check(path, 'read', cwd)


def guard(name):
    """Also enforce when in-process callers invoke builtins directly."""
    def decorate(fn):
        @functools.wraps(fn)
        def run(params, ctx):
            try:
                check_tool(name, params or {}, getattr(ctx, 'cwd', None))
            except PrivateFileError as error:
                return {'ok': False, 'error': str(error), 'status': 'private_file_denied'}
            return fn(params, ctx)
        return run
    return decorate


def _format_rule_modes(rule: dict) -> str:
    kinds = [label for k, label in [('hidden', 'hidden'), ('noRead', 'no-read'), ('noWrite', 'no-write')] if rule.get(k)]
    return ', '.join(kinds) or 'none'


def _local_tty() -> bool:
    try:
        fd = os.open('/dev/tty', os.O_RDWR)
    except OSError:
        return False
    os.close(fd)
    return True


def _run_interactive_browser() -> None:
    """Full-screen ResourceBrowser manager for /private."""
    import resource_ui
    import laintas_cli as lc

    def _items():
        out = []
        for r in rules():
            exists = os.path.lexists(r['path'])
            modes = _format_rule_modes(r)
            badge = modes if exists else f'{modes} · missing'
            out.append(resource_ui.UIItem(
                key=r['path'],
                title=r['path'],
                subtitle=('Target missing on disk (press p to prune)' if not exists
                          else ('Directory' if os.path.isdir(r['path']) else 'File')),
                badge=badge,
                payload=r,
                search_text=modes,
            ))
        return out

    def _detail(item):
        r = item.payload
        info = explain(r['path'])
        status = 'Exists on disk' if info['exists'] else 'Missing / moved (stale rule)'
        lines = [
            f"Path       {r['path']}",
            f"Status     {status}",
            f"Hidden     {'yes' if r['hidden'] else 'no'}",
            f"No-Read    {'yes' if r['noRead'] else 'no'}",
            f"No-Write   {'yes' if r['noWrite'] else 'no'}",
            '',
            'Effective access for AI tools:',
            f"  visible  {'allowed' if info['allowed']['visible'] else 'DENIED'}",
            f"  read     {'allowed' if info['allowed']['read'] else 'DENIED'}",
            f"  write    {'allowed' if info['allowed']['write'] else 'DENIED'}",
            '',
            'Built-in always-protected stores:',
            '  private-files.json · password-vault · session.json · model_keys.json · cookies.json',
            '',
            'Keys: h toggle hidden · r toggle no-read · w toggle no-write',
            '      a add path · s scan workspace · p prune stale · d delete rule',
        ]
        return resource_ui.UIDetail.text(os.path.basename(r['path']) or r['path'], '\n'.join(lines))

    browser = resource_ui.ResourceBrowser(
        title='Private files',
        load_items=_items,
        load_detail=_detail,
        primary_action='toggle_hidden',
        primary_label='Toggle hidden',
        actions=[
            resource_ui.UIAction('a', 'add', 'Add', allow_empty=True),
            resource_ui.UIAction('s', 'scan', 'Scan', allow_empty=True),
            resource_ui.UIAction('h', 'toggle_hidden', 'Hidden'),
            resource_ui.UIAction('r', 'toggle_noread', 'No-Read'),
            resource_ui.UIAction('w', 'toggle_nowrite', 'No-Write'),
            resource_ui.UIAction('p', 'prune', 'Prune stale', allow_empty=True),
            resource_ui.UIAction('d', 'delete', 'Remove', style='class:error'),
        ],
        pane_labels=('PRIVATE RULES', 'DETAILS'),
        empty_message='No custom private rules. Press a to add a path, or s to scan this workspace for sensitive files.',
    )

    feedback = ''
    while True:
        cur_rules = rules()
        stale_n = sum(1 for r in cur_rules if not os.path.lexists(r['path']))
        suffix = f"{len(cur_rules)} rule(s)" + (f" · {stale_n} stale" if stale_n else '')
        browser.title = f'Private files · {suffix}'
        browser.status = feedback
        outcome = browser.run()
        feedback = ''
        if outcome.action == 'cancel':
            break
        if outcome.item:
            browser._last_selected_key = outcome.item.key

        if outcome.action in ('toggle_hidden', 'toggle_noread', 'toggle_nowrite') and outcome.item:
            r = outcome.item.payload
            nh = (not r['hidden']) if outcome.action == 'toggle_hidden' else r['hidden']
            nr = (not r['noRead']) if outcome.action == 'toggle_noread' else r['noRead']
            nw = (not r['noWrite']) if outcome.action == 'toggle_nowrite' else r['noWrite']
            set_rule(r['path'], hidden=nh, noRead=nr, noWrite=nw)
            feedback = 'Rule removed (all flags off).' if not (nh or nr or nw) else f"Updated {os.path.basename(r['path']) or r['path']}."
        elif outcome.action == 'delete' and outcome.item:
            set_rule(outcome.item.key)
            feedback = f"Removed rule for {outcome.item.key}."
        elif outcome.action == 'prune':
            removed = prune_stale()
            feedback = f'Pruned {len(removed)} stale rule(s).' if removed else 'No stale rules to prune.'
        elif outcome.action == 'add':
            try:
                raw_path = input('Path to protect (empty cancels): ').strip()
            except (EOFError, KeyboardInterrupt):
                raw_path = ''
            if raw_path:
                chosen = lc.select_dialog(
                    [
                        ('hidden', 'Invisible to AI listings/search; denies read & write'),
                        ('no-read + no-write', 'Name visible, denies content read & modification'),
                        ('no-read', 'Name visible, denies reading contents'),
                        ('no-write', 'Readable, denies modifications & deletion'),
                    ],
                    title=f'Protection for {raw_path}',
                    full_screen=True,
                    hint='↑↓ choose · Enter apply · Esc cancel',
                )
                if chosen is not None:
                    mode = str(chosen[0])
                    set_rule(
                        raw_path,
                        hidden=(mode == 'hidden'),
                        noRead=('no-read' in mode),
                        noWrite=('no-write' in mode),
                    )
                    feedback = f'Protected {canonical(raw_path)} ({mode}).'
        elif outcome.action == 'scan':
            candidates = scan_sensitive(os.getcwd())
            if not candidates:
                feedback = 'No unprotected sensitive files found in workspace.'
            else:
                rows = [(c['rel'], c['reason']) for c in candidates]
                rows.append(('Protect ALL scanned files (hidden)', f'{len(candidates)} file(s)'))
                chosen = lc.select_dialog(
                    rows,
                    title=f'Sensitive files found ({len(candidates)})',
                    search=True,
                    full_screen=True,
                    hint='Enter protect selected as hidden · Esc cancel',
                )
                if chosen is not None:
                    if chosen[0] == 'Protect ALL scanned files (hidden)':
                        for c in candidates:
                            set_rule(c['path'], hidden=True)
                        feedback = f'Protected {len(candidates)} file(s) as hidden.'
                    else:
                        idx = rows.index(chosen)
                        target = candidates[idx]['path']
                        set_rule(target, hidden=True)
                        feedback = f"Protected {candidates[idx]['rel']} as hidden."
        browser.detail_cache.clear()
        browser.detail = None
        browser.detail_key = ''


def handle_command(parts):
    """Local owner command. Never registered as a model-facing mutation tool."""
    import shlex
    usage = (
        '/private [list | set <path> hidden|no-read|no-write [...] | '
        'remove <path> | check <path> | scan [dir] | status | clean]'
    )
    try:
        if not parts:
            if _local_tty():
                try:
                    _run_interactive_browser()
                    return
                except Exception:
                    pass
            action = 'list'
        else:
            action = parts[0]

        if action == 'list' and len(parts) <= 1:
            current = rules()
            for r in current:
                stale_tag = '  [missing]' if not os.path.lexists(r['path']) else ''
                print(f"{shlex.quote(r['path'])}  {_format_rule_modes(r)}{stale_tag}")
            if not current:
                print('No private file rules. ' + usage)
        elif action == 'status' and len(parts) == 1:
            current = rules()
            stale = [r for r in current if not os.path.lexists(r['path'])]
            print(f"Store: {store_path()}")
            print(f"Custom rules: {len(current)} ({len(stale)} stale)")
            print(f"Native execution gate: {'RESTRICTED (rules active)' if current else 'open (no custom rules)'}")
            print("Always-protected system stores: private-files.json, password-vault, session.json, model_keys.json, cookies.json")
            if stale:
                print("Tip: run `/private clean` to remove stale rules whose target no longer exists.")
        elif action == 'check' and len(parts) == 2:
            info = explain(parts[1])
            print(f"Path:     {info['path']}")
            if info['realpath'] != info['path']:
                print(f"Realpath: {info['realpath']}")
            print(f"Visible:  {'yes' if info['allowed']['visible'] else 'NO'}")
            print(f"Read:     {'yes' if info['allowed']['read'] else 'NO'}")
            print(f"Write:    {'yes' if info['allowed']['write'] else 'NO'}")
            if info['protected_system']:
                print("Source:   built-in system credential/policy protection")
            for r in info['matched_rules']:
                print(f"Rule:     {shlex.quote(r['path'])} ({_format_rule_modes(r)})")
            if not info['protected_system'] and not info['matched_rules']:
                print("Source:   no restricting rule")
        elif action == 'scan' and len(parts) in (1, 2):
            target_dir = parts[1] if len(parts) == 2 else os.getcwd()
            candidates = scan_sensitive(target_dir)
            if not candidates:
                print('No unprotected sensitive files found.')
            else:
                print(f'Found {len(candidates)} unprotected likely-sensitive file(s):')
                for c in candidates:
                    print(f"  {shlex.quote(c['rel'])}  ({c['reason']})")
                print('Protect any item with: /private set <path> hidden  (or run `/private` for interactive picker)')
        elif action == 'clean' and len(parts) == 1:
            removed = prune_stale()
            if not removed:
                print('No stale private file rules found.')
            else:
                for r in removed:
                    print(f"Removed stale rule: {shlex.quote(r['path'])}")
                print(f'Cleaned {len(removed)} stale rule(s).')
        elif action == 'remove' and len(parts) == 2:
            set_rule(parts[1])
            print('Private rule removed.')
        elif action == 'set' and len(parts) >= 3 and set(parts[2:]) <= {'hidden', 'no-read', 'no-write'}:
            set_rule(parts[1], hidden='hidden' in parts[2:], noRead='no-read' in parts[2:], noWrite='no-write' in parts[2:])
            print('Private rule saved. Native AI execution is disabled while rules exist.')
        else:
            print(usage)
    except (OSError, ValueError) as error:
        print(str(error))


def read_text(path, *, encoding='utf-8'):
    check(path, 'read')
    return Path(path).read_text(encoding=encoding)
