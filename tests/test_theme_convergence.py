"""Theme convergence: one role palette drives every surface, and the
/theme TUI's overrides flow through terminal_theme.palette()."""
import colorsys
import json

import pytest

import agents_mode
import laintas_cli
import terminal_theme
import theme_tui


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("LAINTAS_HOME", str(tmp_path))
    terminal_theme._custom_cache.update(path=None, mtime=None, data=None)
    return tmp_path


def _lightness(hexcode: str) -> float:
    red, green, blue = (int(hexcode[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hls(red, green, blue)[1]


# ---------- terminal_theme helpers ----------

def test_scale_brightness_moves_lightness_not_hue():
    brighter = terminal_theme.scale_brightness("#3fb950", 1.2)
    darker = terminal_theme.scale_brightness("#3fb950", 0.8)
    assert _lightness(darker) < _lightness("#3fb950") < _lightness(brighter)
    assert terminal_theme.scale_brightness("not-a-color", 1.2) == "not-a-color"


def test_contrast_ratio_extremes():
    assert terminal_theme.contrast_ratio("#000000", "#ffffff") == pytest.approx(21.0)
    assert terminal_theme.contrast_ratio("#808080", "#808080") == pytest.approx(1.0)


def test_palette_defaults_without_custom_file(home):
    pal = terminal_theme.palette("dark")
    assert pal["muted"] == "#a3adb8"
    assert pal["body"] == ""  # follow the terminal by default
    assert pal["plate_bg"] == "#161b22"


def test_custom_overrides_and_global_factor(home):
    terminal_theme.save_custom(
        {"dark": {"global": 1.2, "roles": {"muted": "#ffffff"}}})
    pal = terminal_theme.palette("dark")
    assert pal["muted"] == "#ffffff"  # role override wins over the factor
    assert _lightness(pal["accent"]) > _lightness(
        terminal_theme.PALETTES["dark"]["accent"])  # factor scaled the rest
    assert terminal_theme.palette("light")["muted"] == "#57606a"  # untouched


def test_broken_custom_file_degrades_to_defaults(home):
    (home / "theme_custom.json").write_text("{nope", encoding="utf-8")
    terminal_theme._custom_cache.update(path=None, mtime=None, data=None)
    assert terminal_theme.palette("dark")["muted"] == "#a3adb8"


def test_rich_styles_follow_overrides(home):
    terminal_theme.save_custom({"dark": {"roles": {"body": "#e6edf3"}}})
    styles = terminal_theme.rich_styles("dark")
    from rich.style import Style
    fg = styles["foreground"]
    fg = fg if isinstance(fg, Style) else Style.parse(fg)
    assert fg.color.get_truecolor().hex == "#e6edf3"


def test_saving_theme_rebuilds_live_console_styles(home, monkeypatch):
    from append_input import AppendConsole

    console = AppendConsole()
    monkeypatch.setattr(laintas_cli, "console", console)
    monkeypatch.setattr(laintas_cli, "_console_theme_pushed", False)
    monkeypatch.setattr(laintas_cli, "_prompt_session", None)
    monkeypatch.setattr(laintas_cli, "get_runtime_config", {"theme": "dark"}.get)
    monkeypatch.setattr(laintas_cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(laintas_cli.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(terminal_theme, "_active", "dark")

    def save_theme():
        terminal_theme.save_custom({"dark": {"roles": {
            "muted": "#b7bec7", "heading": "#99bbff",
        }}})
        return True

    monkeypatch.setattr(theme_tui, "run_theme_tui", save_theme)
    laintas_cli._apply_ui_theme("dark")
    assert console.get_style("muted").color.get_truecolor().hex == "#a3adb8"
    laintas_cli._cmd_theme(["/theme"])
    assert console.get_style("muted").color.get_truecolor().hex == "#b7bec7"
    assert console.get_style("markdown.h1").color.get_truecolor().hex == "#99bbff"


# ---------- agents view derivation ----------

def test_agents_role_table_is_identity_for_dark_defaults(home):
    table = agents_mode._role_hex_table("dark")
    for role, hexv in terminal_theme.PALETTES["dark"].items():
        if hexv and role != "track":
            assert table[hexv.lower()] == hexv


def test_agents_role_table_translates_light(home):
    table = agents_mode._role_hex_table("light")
    assert table["#161b22"] == "#f6f8fa"   # plate_bg role
    assert table["#3fb950"] == "#176f2c"   # accent role
    assert table["#0d1117"] == "#ffffff"   # non-role surface extra


def test_agents_role_table_carries_user_overrides(home):
    terminal_theme.save_custom({"dark": {"roles": {"accent": "#00ff00"}}})
    table = agents_mode._role_hex_table("dark")
    assert table["#3fb950"] == "#00ff00"


# ---------- TUI editor state ----------

def test_editor_adjust_pin_and_reset(home):
    ed = theme_tui.ThemeEditor("dark")
    ed.selected = theme_tui.ROWS.index("muted")
    before = ed.palette()["muted"]
    ed.adjust(1.05)
    assert _lightness(ed.palette()["muted"]) > _lightness(before)
    assert ed.dirty
    ed.reset_row()
    assert ed.palette()["muted"] == before

    ed.selected = theme_tui.ROWS.index("body")
    assert ed.value("body") == ""
    ed.adjust(0.95)  # cannot darken "follow the terminal"
    assert ed.value("body") == ""
    ed.adjust(1.05)  # first brighten pins it
    assert ed.value("body") == "#e6edf3"


def test_editor_global_factor_and_save_roundtrip(home):
    ed = theme_tui.ThemeEditor("dark")
    ed.selected = 0
    ed.adjust(1.05)
    assert ed.factor() == pytest.approx(1.05)
    assert ed.save()
    data = json.loads((home / "theme_custom.json").read_text(encoding="utf-8"))
    assert data["dark"]["global"] == pytest.approx(1.05)
    assert _lightness(terminal_theme.palette("dark")["muted"]) > _lightness(
        terminal_theme.PALETTES["dark"]["muted"])

    ed2 = theme_tui.ThemeEditor("dark")
    ed2.reset_all()
    ed2.save()
    assert terminal_theme.palette("dark")["muted"] == "#a3adb8"


def test_editor_contrast_notes(home):
    ed = theme_tui.ThemeEditor("dark")
    ratio, ok = ed.contrast_note("muted")
    assert ratio > 4.5 and ok
    ratio, ok = ed.contrast_note("plate_bg")
    assert ratio > 7 and ok  # paired text against the plate
    assert ed.contrast_note("body") == (None, True)  # follows the terminal


def test_editor_scrolls_short_terminal_to_selected_role(home, monkeypatch):
    from prompt_toolkit.application import Application, create_app_session
    from prompt_toolkit.application.current import set_app
    from prompt_toolkit.data_structures import Size
    from prompt_toolkit.input import DummyInput
    from prompt_toolkit.keys import Keys
    from prompt_toolkit.output import DummyOutput

    class ShortTerminal(DummyOutput):
        def get_size(self):
            return Size(rows=24, columns=80)

    def check_layout(app):
        with set_app(app):
            selected_list = app.layout.current_window
            down = app.key_bindings.get_bindings_for_keys((Keys.Down,))[-1].handler
            for _ in range(len(theme_tui.ROWS) - 1):
                down(None)
            app.render_counter += 1
            app.renderer.render(app, app.layout)
            assert (len(theme_tui.ROWS) - 1) * 2 in selected_list.render_info.displayed_lines

            down(None)
            app.render_counter += 1
            app.renderer.render(app, app.layout)
            assert selected_list.render_info.displayed_lines[0] == 0
        return False

    monkeypatch.setattr(Application, "run", check_layout)
    with create_app_session(input=DummyInput(), output=ShortTerminal()):
        assert theme_tui.run_theme_tui("dark") is False
