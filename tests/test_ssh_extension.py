"""SSH as an extension: profiles, parsing, pty-only password feeding.

The properties tested here are the ones the design rests on: a profile
never persists a secret, the default connection mode is entering the
remote laintas-cli (child-terminal and plain-shell are explicit flags),
and a vault secret reaches ssh only as pty keystrokes -- never in the
constructed argv or the child environment.
"""
import importlib
import importlib.util
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "extensions" / "ssh"
SECRET = "ssh-test-secret-7f3a9c"


def _load_package():
    name = "laintas_extension_ssh_test"
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(
        name, EXTENSION / "main.py",
        submodule_search_locations=[str(EXTENSION)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


MAIN = _load_package()
STORE = importlib.import_module(f"{MAIN.__name__}.store")
CONNECT = importlib.import_module(f"{MAIN.__name__}.connect")


class HomeCase(unittest.TestCase):
    """A throwaway LAINTAS_HOME so the store writes nowhere real."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="laintas-ssh-")
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(os.path.realpath(self.tmp.name))
        patcher = mock.patch.dict(os.environ,
                                  {"LAINTAS_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        STORE.bind_storage(None)

    def profiles_file(self) -> Path:
        return self.home / "ssh" / "profiles.json"


class StoreTests(HomeCase):
    def test_round_trip_and_no_plaintext_secret(self):
        store = STORE.load_store()
        profile = STORE.add_profile(
            store, "lin7c", "100.112.213.80", user="root", port=22,
            credential_id="cred_0123456789ab")
        STORE.save_store(store)

        raw = self.profiles_file().read_text(encoding="utf-8")
        self.assertNotIn(SECRET, raw)
        self.assertNotIn("password", raw.lower())
        data = json.loads(raw)
        self.assertEqual(data["profiles"][0]["credential_id"],
                         "cred_0123456789ab")

        loaded = STORE.load_store()
        found = STORE.find_profile(loaded, "LIN7C")
        self.assertEqual(found["alias"], "lin7c")
        self.assertEqual(found["host"], profile["host"])
        self.assertEqual(found["port"], 22)
        self.assertEqual(found["mode"], "enter")
        self.assertEqual(STORE.target_of(found), "root@100.112.213.80")

        removed = STORE.remove_profile(loaded, "lin7c")
        self.assertEqual(removed["alias"], "lin7c")
        self.assertIsNone(STORE.find_profile(loaded, "lin7c"))

    def test_duplicate_alias_and_bad_values_rejected(self):
        store = STORE.load_store()
        STORE.add_profile(store, "box", "example.com")
        with self.assertRaises(ValueError):
            STORE.add_profile(store, "BOX", "other.example.com")
        with self.assertRaises(ValueError):
            STORE.add_profile(store, "-evil", "example.com")
        with self.assertRaises(ValueError):
            STORE.add_profile(store, "ok", "-oProxyCommand=x")
        with self.assertRaises(ValueError):
            STORE.add_profile(store, "ok2", "example.com", port=70000)
        with self.assertRaises(ValueError):
            STORE.add_profile(store, "ok3", "example.com", mode="tunnel")


class ParseTests(unittest.TestCase):
    def test_default_mode_is_enter_via_no_flag(self):
        alias, mode = MAIN.parse_connect_args(["lin7c"])
        self.assertEqual(alias, "lin7c")
        self.assertIsNone(mode)  # resolved to the profile default: enter

    def test_term_and_shell_flags(self):
        self.assertEqual(MAIN.parse_connect_args(["lin7c", "--term"]),
                         ("lin7c", "term"))
        self.assertEqual(MAIN.parse_connect_args(["lin7c", "--shell"]),
                         ("lin7c", "shell"))

    def test_conflicting_and_unknown_flags_rejected(self):
        with self.assertRaises(ValueError):
            MAIN.parse_connect_args(["lin7c", "--term", "--shell"])
        with self.assertRaises(ValueError):
            MAIN.parse_connect_args(["lin7c", "--tunnel"])
        with self.assertRaises(ValueError):
            MAIN.parse_connect_args([])

    def test_add_args(self):
        fields = MAIN.parse_add_args(
            ["lin7c", "root@100.112.213.80", "--port", "2222",
             "--jump", "bastion.example.com", "--cred", "cred_abc"])
        self.assertEqual(fields["user"], "root")
        self.assertEqual(fields["host"], "100.112.213.80")
        self.assertEqual(fields["port"], "2222")
        self.assertEqual(fields["jump"], "bastion.example.com")
        self.assertEqual(fields["credential_id"], "cred_abc")
        with self.assertRaises(ValueError):
            MAIN.parse_add_args(["only-alias"])
        with self.assertRaises(ValueError):
            MAIN.parse_add_args(["a", "h", "--bogus", "x"])


class ArgvTests(unittest.TestCase):
    def _profile(self):
        return {"alias": "lin7c", "host": "example.com", "user": "root",
                "port": 2222, "jump": "", "credential_id": "cred_x",
                "remote_cli": "laintas-cli", "mode": "enter"}

    def test_enter_argv_runs_remote_cli_without_secret(self):
        argv = CONNECT.build_ssh_argv(self._profile(), "enter")
        self.assertEqual(argv[0], "ssh")
        self.assertIn("-tt", argv)
        self.assertIn("root@example.com", argv)
        self.assertEqual(argv[-1], "laintas-cli")
        self.assertNotIn(SECRET, " ".join(argv))
        self.assertFalse(any("StrictHostKeyChecking" in a for a in argv))

    def test_shell_argv_has_no_remote_command(self):
        argv = CONNECT.build_ssh_argv(self._profile(), "shell")
        self.assertNotIn("laintas-cli", argv)
        self.assertEqual(argv[-1], "root@example.com")

    def test_jump_host_becomes_dash_j(self):
        profile = self._profile()
        profile["jump"] = "bastion.example.com"
        argv = CONNECT.build_ssh_argv(profile, "shell")
        self.assertEqual(argv[argv.index("-J") + 1], "bastion.example.com")

    def test_option_injection_rejected(self):
        profile = self._profile()
        profile["host"] = "-oProxyCommand=touch /tmp/pwned"
        with self.assertRaises(ValueError):
            CONNECT.build_ssh_argv(profile, "shell")


class FakeSshCase(unittest.TestCase):
    """A fake `ssh` that asks for a password and records argv + env."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="laintas-fakessh-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(os.path.realpath(self.tmp.name))
        self.record = self.dir / "record.txt"
        script = self.dir / "ssh"
        script.write_text(
            "#!/bin/sh\n"
            f"printf 'ARGV:%s\\n' \"$*\" >> {self.record}\n"
            f"env >> {self.record}.env\n"
            # Real ssh turns pty echo off before prompting; mirror that.
            "stty -echo\n"
            "printf \"root@example.com's password: \"\n"
            "IFS= read -r pw\n"
            "stty echo\n"
            "printf '\\n'\n"
            f"if [ \"$pw\" = \"{SECRET}\" ]; then echo AUTH_OK; "
            "else echo AUTH_FAIL; fi\n"
            "echo \"remote-ready $*\"\n",
            encoding="utf-8")
        script.chmod(stat.S_IRWXU)
        self.script = str(script)

    def test_password_fed_only_via_pty(self):
        out_path = self.dir / "out.txt"
        devnull = os.open("/dev/null", os.O_RDONLY)
        out_fd = os.open(str(out_path), os.O_WRONLY | os.O_CREAT)
        try:
            code = CONNECT.run_interactive(
                [self.script, "-tt", "--", "root@example.com",
                 "laintas-cli"],
                SECRET, stdin_fd=devnull, stdout_fd=out_fd)
        finally:
            os.close(devnull)
            os.close(out_fd)
        self.assertEqual(code, 0)
        output = out_path.read_text(encoding="utf-8", errors="replace")
        self.assertIn("AUTH_OK", output)
        self.assertIn("laintas-cli", output)
        record = self.record.read_text(encoding="utf-8")
        env_record = Path(str(self.record) + ".env").read_text(
            encoding="utf-8")
        self.assertNotIn(SECRET, record)
        self.assertNotIn(SECRET, env_record)
        self.assertNotIn(SECRET, output)


class VaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="laintas-vault-")
        self.addCleanup(self.tmp.cleanup)
        import password_vault as pv
        self.pv = pv
        self.vault = pv.PasswordVault(str(Path(self.tmp.name) / "vault"))
        self.vault.create("test passphrase")
        self.vault.lock()

    def test_secret_kind_entry_resolved_by_id_after_unlock(self):
        self.vault.unlock("test passphrase")
        entry_id = self.vault.add_entry(
            "ssh box", [], kind="secret", secret=SECRET)
        self.vault.lock()
        secret, username = CONNECT.get_vault_secret(
            entry_id, vault=self.vault,
            passphrase_prompt=lambda: "test passphrase")
        self.assertEqual(secret, SECRET)
        self.assertIsNone(username)

    def test_login_kind_entry_yields_password(self):
        self.vault.unlock("test passphrase")
        entry_id = self.vault.add_entry(
            "web login", ["https://example.com"], username="root",
            password=SECRET)
        secret, username = CONNECT.get_vault_secret(
            entry_id, vault=self.vault,
            passphrase_prompt=lambda: "unused")
        self.assertEqual(secret, SECRET)
        self.assertEqual(username, "root")

    def test_wrong_passphrase_rejected(self):
        with self.assertRaises(CONNECT.SshError):
            CONNECT.get_vault_secret(
                "cred_whatever", vault=self.vault,
                passphrase_prompt=lambda: "wrong passphrase")


class RegistrationTests(unittest.TestCase):
    def test_setup_registers_ssh_command(self):
        registered = {}

        class FakeCtx:
            name = "ssh"
            console = None
            cwd = "."
            data_dir = Path(tempfile.mkdtemp(prefix="laintas-ssh-reg-"))

            def register_command(self, name, handler, **kwargs):
                registered[name] = (handler, kwargs)

        ctx = FakeCtx()
        self.addCleanup(MAIN.teardown)
        MAIN.setup(ctx)
        self.assertIn("ssh", registered)
        handler, kwargs = registered["ssh"]
        self.assertIs(handler, MAIN.handle)
        subcommands = {name for name, _ in kwargs["subcommands"]}
        self.assertTrue({"list", "add", "show", "remove"} <= subcommands)
        MAIN.teardown()


class PackagingTests(unittest.TestCase):
    def test_ssh_is_bundled_official_and_shipped(self):
        import paths
        try:
            paths.require_account_selected()
        except paths.AccountSelectionError:
            paths.configure_account("")
        import extension_runtime
        from scripts import build_official_extensions

        self.assertIn("ssh", extension_runtime.BUNDLED_EXTENSIONS)
        self.assertIn("ssh", build_official_extensions.OFFICIAL_NAMES)
        manifest = json.loads((ROOT / "package_manifest.json").read_text(encoding="utf-8"))
        self.assertIn("extensions/ssh", manifest["data_dirs"])

        for retired in ("issues", "swebench", "blindpick"):
            self.assertNotIn(retired, extension_runtime.BUNDLED_EXTENSIONS)
            self.assertNotIn(retired, build_official_extensions.OFFICIAL_NAMES)
            self.assertNotIn(f"extensions/{retired}", manifest["data_dirs"])


if __name__ == "__main__":
    unittest.main()
