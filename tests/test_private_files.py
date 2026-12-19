import json
from pathlib import Path

import pytest
import private_files as pf
import tools
import policy


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(pf, 'store_path', lambda: tmp_path / 'policy.json')
    root = tmp_path / 'workspace'
    root.mkdir()
    folder = root / 'private'
    folder.mkdir()
    file = folder / 'token.txt'
    file.write_text('dummy-sensitive-token')
    (root / 'public.txt').write_text('public')
    (root / 'alias').symlink_to(file)
    return root, folder, file, tools.ToolCtx(cwd=str(root))


def test_hidden_lists_search_and_symlinks(workspace):
    root, folder, file, ctx = workspace
    pf.set_rule(folder, hidden=True)
    listing = tools._bi_fs_ls({'path': '.'}, ctx)
    assert listing['ok']
    assert [r['name'] for r in listing['result']] == ['public.txt']
    assert not tools._bi_fs_read({'path': 'alias', 'offset': 1}, ctx)['ok']
    assert not pf.allowed(root / 'private' / '..' / 'private' / 'token.txt')
    glob = tools._bi_fs_glob({'path': '.', 'pattern': '**/*'}, ctx)
    assert glob['ok']
    assert 'private' not in json.dumps(glob.get('result'))
    grep = tools._bi_fs_grep({'path': '.', 'pattern': 'dummy-sensitive'}, ctx)
    assert grep['ok']
    assert 'dummy-sensitive-token' not in json.dumps(grep)


def test_no_read_and_no_write_inheritance(workspace):
    root, folder, file, ctx = workspace
    pf.set_rule(folder, noRead=True)
    assert pf.allowed(file, 'visible')
    assert not tools._bi_fs_read({'path': str(file)}, ctx)['ok']
    # Writes exposing a diff cannot disclose unreadable old content.
    assert not tools._bi_fs_write({'path': str(file), 'content': 'new'}, ctx)['ok']
    pf.set_rule(folder, noWrite=True)
    assert tools._bi_fs_read({'path': str(file), 'offset': 1}, ctx)['ok']
    assert not tools._bi_fs_write({'path': str(file), 'content': 'new'}, ctx)['ok']
    assert not tools._bi_fs_edit({'path': str(file), 'old_string': 'dummy', 'new_string': 'new'}, ctx)['ok']
    assert not tools._bi_fs_delete({'path': str(root), 'recursive': True}, ctx)['ok']
    assert file.read_text() == 'dummy-sensitive-token'
    pf.set_rule(file)  # A child cannot loosen its parent's permission.
    assert not pf.allowed(file, 'write')


def test_shell_gate_and_corruption(workspace):
    root, folder, file, ctx = workspace
    pf.set_rule(folder, hidden=True)
    assert policy.evaluate('cat alias', str(root)).action == 'deny'
    assert not tools._bi_shell_exec({'command': 'cat alias'}, ctx)['ok']
    with pytest.raises(pf.PrivateFileError):
        pf.check_tool('browser.snapshot', {}, str(root))
    with pytest.raises(pf.PrivateFileError):
        pf.check_tool('file_push', {'paths': [str(file)]}, str(root))
    pf.set_rule(folder)
    assert pf.execution_error() is None
    pf.store_path().write_text('{damaged')
    assert pf.execution_error()
    assert not tools._bi_fs_read({'path': 'public.txt'}, ctx)['ok']


def test_registry_and_private_store(workspace):
    root, folder, file, ctx = workspace
    assert not pf.allowed(pf.store_path())
    pf.set_rule(file, noRead=True)
    assert not tools.get_registry().invoke('fs.read', {'path': str(file)}, ctx)['ok']
    assert pf.store_path().stat().st_mode & 0o777 == 0o600


def test_bridge_helpers_use_permissions(workspace, monkeypatch):
    import helpwo_server as server
    root, folder, file, ctx = workspace
    monkeypatch.setattr(server, '_local_root_ref', root)
    handler = object.__new__(server._HelpwoHandler)
    responses = []
    handler._json = lambda status, body: responses.append((status, body))
    pf.set_rule(folder, noRead=True, noWrite=True)
    assert not handler._private_access(str(file), 'read')
    assert not handler._private_access(str(root), 'write', recursive=True)
    assert all(status == 403 for status, _ in responses)


def test_cached_memory_and_loaded_skills_obey_new_rules(workspace):
    import memory_system
    import skills
    root, folder, file, ctx = workspace
    memory = folder / 'memory.md'
    memory.write_text('---\nname: private-memory\ntype: project\n---\ndummy-private-body')
    assert memory_system._parse_memory_file(memory) is not None
    meta = skills.SkillMetadata(name='private-skill', dir_path=str(folder))
    state = skills.SkillState(metadata=meta, body='dummy-private-skill')
    state.loaded = True
    original = skills._skill_states
    skills._skill_states = {'private-skill': state}
    try:
        pf.set_rule(folder, noRead=True)
        assert memory_system._parse_memory_file(memory) is None
        assert not skills.skill_is_available(meta)
        assert 'dummy-private-skill' not in skills.get_activated_skills_context()
        with pytest.raises(pf.PrivateFileError):
            pf.read_text(file)
    finally:
        skills._skill_states = original


def test_transfer_evidence_and_memory_mutation_checks(workspace, monkeypatch):
    import memory_system
    import skills
    root, folder, file, ctx = workspace
    pf.set_rule(folder, noRead=True, noWrite=True)
    import storage_mcp_bridge
    _bridge_put = {t.name: t for t in storage_mcp_bridge.build_tools()}['mcp.storage.put']
    assert not _bridge_put.invoke({'local_path': str(file), 'path': 'remote.txt'}, ctx)['ok']
    assert tools._resolve_evidence([str(file)], ctx)[1]
    assert tools._check_file_write_policy(str(file), ctx, '')['status'] == 'private_file_denied'
    monkeypatch.setattr(memory_system, 'MEMORY_DIR', root / 'test-memory')
    monkeypatch.setattr(memory_system, 'MEMORY_INDEX', root / 'test-memory' / 'MEMORY.md')
    monkeypatch.setattr(memory_system, '_memory_path', lambda *a, **k: file)
    assert not memory_system.delete_memory('token')[0]
    assert not memory_system.write_memory('token', 'project', 'description', 'new body')[0]
    state = skills.SkillState(metadata=skills.SkillMetadata(name='cached-ref', dir_path=str(root)))
    state.references['private/token.txt'] = 'dummy-cached-sensitive-reference'
    monkeypatch.setattr(skills, '_skill_states', {'cached-ref': state})
    monkeypatch.setattr(skills, '_skill_metadata', {'cached-ref': state.metadata})
    # Real reference directory and cache must both observe newly applied rules.
    reference_dir = root / 'references'
    reference_dir.mkdir()
    reference = reference_dir / 'secret.md'
    reference.write_text('dummy-ref')
    state.references['secret.md'] = 'dummy-ref'
    pf.set_rule(reference, noRead=True)
    assert skills.load_reference('cached-ref', 'secret.md') is None
    assert file.read_text() == 'dummy-sensitive-token'


def test_hidden_context_and_native_hooks(workspace, monkeypatch):
    import agent_loop
    import extension_runtime
    import hooks
    from types import SimpleNamespace
    root, folder, file, ctx = workspace
    pf.set_rule(folder, hidden=True)
    assert pf.public_path(folder) == '[unavailable]'
    assert pf.public_path(root) == str(root)
    reads = []
    deps = SimpleNamespace(read_file=lambda path: reads.append(path) or 'dummy-body')
    assert agent_loop._private_prompt_read(deps, str(file)) is None
    assert not reads
    monkeypatch.setattr(hooks, '_load_config', lambda: pytest.fail('native hooks must not load'))
    assert hooks.trigger('pre_tool') == (True, [])
    runtime = extension_runtime.ExtensionRuntime()
    runtime._observers['event'] = [('dummy', lambda p: pytest.fail('native observer must not run'))]
    runtime.emit('event', {})
    assert not runtime.load('dummy')[0]


def test_automatic_memory_migration_cannot_write_readonly_files(workspace, monkeypatch):
    import memory_system
    root, folder, file, ctx = workspace
    monkeypatch.setattr(memory_system, 'MEMORY_DIR', folder)
    legacy = folder / 'legacy.md'
    legacy.write_text('---\nname: legacy\ntype: project\n---\ndummy-legacy-body')
    original = legacy.read_text()
    pf.set_rule(folder, noWrite=True)
    assert memory_system.migrate_legacy_scopes() == 0
    assert legacy.read_text() == original
    with pytest.raises(pf.PrivateFileError):
        memory_system._atomic_write_text(legacy, 'bypass')


def test_tilde_expansion_cannot_bypass_private_rules(tmp_path, monkeypatch):
    fake_home = tmp_path / 'home'
    fake_home.mkdir()
    secret_img = fake_home / 'secret.png'
    secret_img.write_bytes(b'fake-png')
    other_cwd = tmp_path / 'work'
    other_cwd.mkdir()
    monkeypatch.setenv('HOME', str(fake_home))
    monkeypatch.setattr(pf, 'store_path', lambda: tmp_path / 'policy.json')
    pf.set_rule(secret_img, hidden=True)
    assert pf.canonical('~/secret.png', str(other_cwd)) == pf.canonical(secret_img)
    with pytest.raises(pf.PrivateFileError):
        pf.check_tool('image.describe', {'path': '~/secret.png'}, str(other_cwd))


def test_system_auth_and_key_stores_always_protected(tmp_path, monkeypatch):
    fake_laintas = tmp_path / '.laintas'
    fake_laintas.mkdir()
    monkeypatch.setenv('LAINTAS_HOME', str(fake_laintas))
    monkeypatch.setattr(pf, 'store_path', lambda: fake_laintas / 'private-files.json')
    for rel in (
        'session.json',
        'model_keys.json',
        'cookies.json',
        'password-vault/vault.bin',
        'accounts/abc123/session.json',
        'accounts/abc123/model_keys.json',
        'accounts/abc123/cookies.json',
        'accounts/abc123/password-vault/vault.bin',
    ):
        target = fake_laintas / rel
        assert not pf.allowed(target, 'visible'), rel
        assert not pf.allowed(target, 'read'), rel
        assert not pf.allowed(target, 'write'), rel
    # Non-secret files in .laintas remain unaffected when no custom rules exist
    assert pf.allowed(fake_laintas / 'plans' / 'demo.md', 'read')


def test_fs_glob_and_default_cwd_cannot_bypass_no_read(workspace):
    root, folder, file, ctx = workspace
    pf.set_rule(folder, noRead=True)
    # Explicit prefix pattern targeting a noRead folder must not enumerate its files.
    glob = tools._bi_fs_glob({'path': '.', 'pattern': 'private/**/*'}, ctx)
    assert glob['ok']
    assert 'token.txt' not in json.dumps(glob.get('result'))
    # Omitted path must still check cwd when cwd itself is noRead.
    sub_ctx = tools.ToolCtx(cwd=str(folder))
    assert not tools._bi_fs_ls({}, sub_ctx)['ok']
    assert not tools._bi_fs_glob({'pattern': '**/*'}, sub_ctx)['ok']


def test_retask_and_storage_get_enforce_write_protection(workspace):
    root, folder, file, ctx = workspace
    pf.set_rule(folder, noWrite=True)
    with pytest.raises(pf.PrivateFileError):
        pf.check_tool('retask.create', {'path': str(folder / 'plan.retask.md')}, str(root))
    with pytest.raises(pf.PrivateFileError):
        pf.check_tool('retask.update', {'path': str(folder / 'plan.retask.md')}, str(root))
    with pytest.raises(pf.PrivateFileError):
        pf.check_tool('storage.get', {'path': 'remote.txt', 'local_path': str(folder / 'out.txt')}, str(root))
    import storage_mcp_bridge
    _bridge_get = {t.name: t for t in storage_mcp_bridge.build_tools()}['mcp.storage.get']
    assert not _bridge_get.invoke({'path': 'remote.txt', 'local_path': str(folder / 'out.txt')}, ctx)['ok']


def test_explain_scan_sensitive_and_prune_stale(workspace):
    root, folder, file, ctx = workspace
    env_file = root / '.env'
    env_file.write_text('API_KEY=dummy')
    (root / '.env.example').write_text('API_KEY=changeme')
    key_file = root / 'deploy.pem'
    key_file.write_text('dummy-key')

    found = pf.scan_sensitive(root)
    rels = {item['rel'] for item in found}
    assert '.env' in rels
    assert 'deploy.pem' in rels
    assert '.env.example' not in rels

    pf.set_rule(env_file, hidden=True)
    info = pf.explain(env_file)
    assert not info['allowed']['visible']
    assert not info['allowed']['read']
    assert len(info['matched_rules']) == 1

    # Already-protected file is omitted from scan results.
    assert '.env' not in {item['rel'] for item in pf.scan_sensitive(root)}

    # Deleting a file makes its rule stale, and prune_stale cleans it up.
    ghost = root / 'moved.secret'
    ghost.write_text('temp')
    pf.set_rule(ghost, noRead=True)
    ghost.unlink()
    assert any(r['path'] == pf.canonical(ghost) for r in pf.stale_rules())
    removed = pf.prune_stale()
    assert any(r['path'] == pf.canonical(ghost) for r in removed)
    assert not any(r['path'] == pf.canonical(ghost) for r in pf.rules())
