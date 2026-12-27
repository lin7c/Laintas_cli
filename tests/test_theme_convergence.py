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
    # Classic long-used Laintas dark palette defaults.
    assert pal["muted"] == "#8b949e"
    assert pal["subtle"] == "#6e7681"
    assert pal["success"] == "#4ade80"
    assert pal["error"] == "#f85149"
    assert pal["agent"] == "#a78bfa"
    assert pal["rule"] == "#30363d"
    assert pal["tool_name"] == "#2ea043"
    assert pal["tool_bg"] == "#161b22"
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
    assert terminal_theme.palette("dark")["muted"] == "#8b949e"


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
    assert console.get_style("muted").color.get_truecolor().hex == "#8b949e"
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
    assert terminal_theme.palette("dark")["muted"] == "#8b949e"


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
            assert theme_tui.list_line_for_row(len(theme_tui.ROWS) - 1) in selected_list.render_info.displayed_lines

            down(None)
            app.render_counter += 1
            app.renderer.render(app, app.layout)
            assert selected_list.render_info.displayed_lines[0] == 0
        return False

    monkeypatch.setattr(Application, "run", check_layout)
    with create_app_session(input=DummyInput(), output=ShortTerminal()):
        assert theme_tui.run_theme_tui("dark") is False


# ---------- classic tool rows, inline diffs & full-surface wiring ----------

def test_tool_row_and_inline_diff_preserve_green_and_red_on_surface(home):
    import io
    from rich.theme import Theme
    from append_input import AppendConsole
    import transcript_view

    theme = Theme(terminal_theme.rich_styles("dark"))
    console = AppendConsole(
        file=io.StringIO(), force_terminal=True, color_system="truecolor",
        theme=theme, width=100, highlight=False, no_color=False,
    )
    console.style_resolver = terminal_theme.StyleResolver(theme.styles, "dark")

    ev = {
        "tool_name": "shell.exec",
        "display_name": "Shell",
        "summary": "ls -la",
        "ok": True,
        "returncode": 0,
        "content": "a\nb",
    }
    transcript_view.bg_print(console, transcript_view.tool_row(ev, 100), 100)
    transcript_view.emit_simple_diff(console, "@@ -1,2 +1,2 @@\n-old\n+new\n")
    out = console.file.getvalue()

    # Background is #161b22 (22,27,34), dot is #4ade80 (74,222,128),
    # tool name is #2ea043 (46,160,67), args are #8b949e (139,148,158).
    assert "38;2;74;222;128;48;2;22;27;34m●" in out
    assert "38;2;46;160;67;48;2;22;27;34mShell" in out
    assert "38;2;139;148;158;48;2;22;27;34mls -la" in out
    # Inline diff preserves green + and red - on surface background.
    assert "38;2;74;222;128;48;2;22;27;34m┃+new" in out
    assert "38;2;248;81;73;48;2;22;27;34m┃-old" in out


def test_custom_theme_flows_to_all_surfaces(home, monkeypatch):
    import active_tui
    import agent_loop
    import download_progress
    import resource_ui
    import terminal_layout
    import vault_tui

    terminal_theme.save_custom({
        "dark": {
            "roles": {
                "tool_name": "#00cc88",
                "tool_bg": "#111820",
                "shimmer": "#38bdf8",
                "accent": "#22d3ee",
                "success": "#10b981",
                "warning": "#f59e0b",
                "error": "#ef4444",
                "logo_accent": "#fb7185",
                "plate_bg": "#101620",
                "selected_bg": "#1e293b",
                "menu_fg": "#e2e8f0",
                "code": "#f472b6",
            }
        }
    })
    monkeypatch.setattr(terminal_theme, "_active", "dark")
    monkeypatch.setattr(laintas_cli, "_ui_theme_mode", lambda: "dark")

    # Rich styles pick up custom tool_name, tool_bg surface, and inline code.
    rs = terminal_theme.rich_styles("dark")
    assert rs["tool.name"] == "#00cc88"
    assert rs["surface"] == "on #111820"
    assert rs["markdown.code"] == "#f472b6"

    # Prompt & dialog styles pick up custom logo_accent / plate_bg / selected_bg.
    pstyle = laintas_cli._build_prompt_style()
    assert pstyle.get_attrs_for_style_str("class:rprompt-logo-gt").color == "fb7185"
    dstyle = laintas_cli._build_dialog_style()
    assert dstyle.get_attrs_for_style_str("class:selected").bgcolor == "1e293b"

    # Markdown green-red preset follows custom theme colors dynamically.
    md_pal = laintas_cli._load_markdown_palette("green-red")
    assert "#ef4444" in md_pal["h3"]

    # Thinking shimmer adapts to custom shimmer hex instead of hardcoded green.
    base, grad = terminal_theme.shimmer_gradient("dark")
    assert base != terminal_theme._CLASSIC_SHIMMER_BASE
    assert len(grad) == 8
    segs = agent_loop._shimmer_segments("Thinking…", 0.2)
    assert any(style for style, _ in segs)

    # ResourceBrowser / terminal_layout dark mode now honors custom theme.
    rb_style = terminal_layout.themed_style(resource_ui._STYLE)
    assert rb_style.get_attrs_for_style_str("class:accent").color == "22d3ee"

    # active_tui & vault_tui pick up success / warning / plate_bg.
    at_style = active_tui._theme_style()
    assert at_style.get_attrs_for_style_str("class:dot.good").color == "10b981"
    vt_style = vault_tui._theme_style()
    assert vt_style.get_attrs_for_style_str("class:header").bgcolor == "101620"

    # DownloadMeter reads from terminal_theme.
    meter = download_progress.DownloadMeter("file.bin", 100)
    assert meter.styles["accent"] == "#22d3ee"
    assert meter.styles["error"] == "#ef4444"


def test_editor_hue_saturation_hex_swatch_preset_and_groups(home):
    ed = theme_tui.ThemeEditor("dark", theme_setting="auto")
    # Jump across groups with Tab / Shift+Tab.
    ed.next_group(1)
    assert theme_tui.ROWS[ed.selected] == "body"
    ed.next_group(1)
    assert theme_tui.ROWS[ed.selected] == "tool_name"

    # Hue & saturation shift modify the role cleanly.
    before = ed.value("tool_name")
    ed.adjust_hue(30.0)
    after_hue = ed.value("tool_name")
    assert after_hue != before
    ed.adjust_saturation(-0.2)
    assert ed.value("tool_name") != after_hue

    # Direct #Hex editing (including #RGB shorthand and validation).
    assert ed.begin_hex_edit()
    ed.hex_buffer = "nothex"
    assert not ed.commit_hex_edit()
    assert ed.hex_error
    ed.hex_buffer = "4f8"
    assert ed.commit_hex_edit()
    assert ed.value("tool_name") == "#44ff88"

    # Pinnable role unpins back to Follow terminal with "auto".
    ed.selected = theme_tui.ROWS.index("body")
    ok, _ = ed.set_role_hex("#ccddee")
    assert ok and ed.value("body") == "#ccddee"
    ok, _ = ed.set_role_hex("auto")
    assert ok and ed.value("body") == ""

    # Swatch picker previews live and reverts on Esc, commits on Enter.
    ed.selected = theme_tui.ROWS.index("tool_name")
    saved_val = ed.value("tool_name")
    assert ed.begin_swatch_pick()
    ed.move_swatch(1)
    assert ed.value("tool_name") != saved_val
    assert ed.cancel_submode()
    assert ed.value("tool_name") == saved_val

    assert ed.begin_swatch_pick()
    ed.move_swatch(2)
    picked = theme_tui.COLOR_SWATCHES[ed.swatch_index][1]
    assert ed.commit_swatch_pick()
    assert ed.value("tool_name") == picked

    # Preset cycle + save/reload roundtrip.
    ed.cycle_preset(1)
    assert ed.preset() == "high-contrast"
    ed.cycle_theme_setting(1)
    assert ed.theme_setting == "dark"
    assert ed.save()
    assert theme_tui.take_saved_theme_setting() == "dark"
    assert terminal_theme.palette("dark")["muted"] == "#a3adb8"
    ed_reloaded = theme_tui.ThemeEditor("dark")
    assert ed_reloaded.preset() == "high-contrast"
