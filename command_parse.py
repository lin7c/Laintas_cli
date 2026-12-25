"""Shell command decomposition for policy evaluation.

Why this exists: matching a regex against the raw command line is the bug class
Adversa named GuardFall — the guard inspects what the user typed, then Bash
unwinds the quoting and runs something else. ``\\rm``, ``"rm"``, ``r''m``,
``$X``, ``eval "…"`` and ``… | sh`` all reach the same syscall as ``rm``, and a
string match sees five different strings.

The approach here is deliberately *not* "emulate Bash". That is unwinnable —
arbitrary expansion is Turing-complete and any partial emulation becomes its own
bypass surface. Instead:

  1. Tokenize with quote and escape state, and split on real operators only, so a
     ``;`` inside a string is not a command separator.
  2. Canonicalise what can be resolved with certainty: quote splicing, backslash
     escapes, leading ``VAR=value`` assignments, literal variables assigned
     earlier in the same line, absolute paths.
  3. Look *inside* shell wrappers — ``eval``, ``sh -c``, a pipe into ``sh`` —
     because the payload is the thing worth judging, not the wrapper.
  4. Refuse to guess about the rest. A command word that comes out of ``$(…)``
     or an unknown variable is reported as UNRESOLVED, and the caller is expected
     to treat that as untrusted rather than as harmless.

Point 4 is the design: the analyser's job is to be honest about what it could not
determine, so the policy can fail closed on ambiguity instead of failing open.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

# Interpreters that take a command string as an argument. The payload passed to
# these is analysed recursively — a rule that inspects only the wrapper sees
# `bash` and waves through whatever it was handed.
_SHELL_WRAPPERS = {"sh", "bash", "zsh", "dash", "ksh", "ash", "busybox"}
_WRAPPER_STRING_FLAGS = {"-c", "--command"}


def _is_wrapper_string_flag(word: str) -> bool:
    """True for `-c`, `--command`, or combined short flags containing `c` (e.g. `-lc`, `-ec`)."""
    if word in _WRAPPER_STRING_FLAGS:
        return True
    if (len(word) >= 2 and word.startswith("-") and not word.startswith("--")
            and word[1:].isalpha() and "c" in word[1:]):
        return True
    return False

# Commands that consume a shell script on stdin. `echo "rm -rf /" | sh` is the
# canonical form of this trick.
_STDIN_SHELLS = _SHELL_WRAPPERS | {"eval"}

# Programs whose own arguments are another command: `nohup rm -rf /` runs `rm`,
# not `nohup`. The parser already looks inside interpreters (`sh -c …`); these are
# the same idea from the other direction, and were the other half of the hole —
# a rule that reads only the first word sees `nohup` and waves the payload past.
_TRANSPARENT_PREFIXES = {"nohup", "command", "exec", "setsid", "env", "sudo", "nice", "time", "stdbuf", "timeout"}

# Short/long options that consume a following separate value argument for
# prefixes that we unwrap structurally.
_PREFIX_VALUE_FLAGS: dict[str, set[str]] = {
    "sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-T", "-U",
             "--user", "--group", "--chdir", "--host", "--prompt", "--role", "--type"},
    "nice": {"-n", "--adjustment"},
    "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
    "timeout": {"-k", "-s", "--kill-after", "--signal"},
    "env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"},
}


def _prefix_payload(program: str, rest: list) -> str:
    """The command a transparent prefix will run, or "" if none is left.

    Bias is toward surfacing a candidate: when in doubt the remainder is returned
    for re-analysis, because an extra command inspected is safe while a command
    skipped is the bypass this closes.
    """
    value_flags = _PREFIX_VALUE_FLAGS.get(program, set())
    idx = 0
    n = len(rest)
    saw_timeout_duration = False
    while idx < n:
        word = rest[idx]
        if word == "--":
            idx += 1
            break
        if word.startswith("-"):
            if word in value_flags and idx + 1 < n:
                idx += 2
                continue
            idx += 1
            continue
        if program in ("env", "sudo") and _ASSIGNMENT_RE.match(word):
            idx += 1
            continue
        if program == "timeout" and not saw_timeout_duration:
            saw_timeout_duration = True
            idx += 1
            continue
        return " ".join(rest[idx:])
    if idx < n:
        return " ".join(rest[idx:])
    return ""

_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")

#: Marker used in place of a command word that cannot be resolved statically.
UNRESOLVED = "\x00unresolved\x00"

# Risk flags. These describe *how* a command was written, independent of what it
# does, and exist so policy can treat obfuscation itself as a signal.
RISK_SUBSTITUTION = "command_substitution"   # $( … ) or backticks
RISK_INDIRECT = "indirect_command"           # command word came from a variable
RISK_WRAPPER = "shell_wrapper"               # eval / sh -c / … | sh
RISK_UNRESOLVED = "unresolved_command"       # could not determine what runs
RISK_OPAQUE_PAYLOAD = "opaque_payload"       # a script/blob we cannot read, not a substitution


@dataclass
class Segment:
    """One command in a pipeline or chain, after canonicalisation."""
    raw: str
    command: str                 # canonical form, e.g. "rm -rf /"
    program: str                 # resolved program name, e.g. "rm"; may be UNRESOLVED
    risks: set = field(default_factory=set)

    @property
    def resolved(self) -> bool:
        return self.program != UNRESOLVED


@dataclass
class Analysis:
    segments: list
    risks: set

    @property
    def commands(self) -> list:
        """Canonical command strings — what policy rules should match against."""
        return [s.command for s in self.segments if s.command]

    @property
    def unresolved(self) -> bool:
        return RISK_UNRESOLVED in self.risks


def _split_tokens(text: str) -> tuple:
    """Split a command line into (tokens, operators_seen), respecting quoting.

    Returns tokens where each token keeps its original quoting so the caller can
    decide whether to unquote — separators inside quotes are not separators.
    """
    tokens, current = [], []
    operators = []
    i, n = 0, len(text)
    quote = None          # None | "'" | '"'
    in_backtick = False   # ` … ` command substitution
    depth = 0             # $( … ) / <( … ) nesting

    def flush():
        if current:
            tokens.append("".join(current))
            current.clear()

    while i < n:
        ch = text[i]

        if quote == "'":
            current.append(ch)
            if ch == "'":
                quote = None
            i += 1
            continue

        if quote == '"':
            current.append(ch)
            if ch == "\\" and i + 1 < n:
                current.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                quote = None
            i += 1
            continue

        if in_backtick:
            current.append(ch)
            if ch == "\\" and i + 1 < n:
                current.append(text[i + 1])
                i += 2
                continue
            if ch == "`":
                in_backtick = False
            i += 1
            continue

        if ch == "\\" and i + 1 < n:
            current.append(ch)
            current.append(text[i + 1])
            i += 2
            continue

        if ch == "`":
            in_backtick = True
            current.append(ch)
            i += 1
            continue

        if ch in ("'", '"'):
            quote = ch
            current.append(ch)
            i += 1
            continue

        if ch in ("$", "<", ">") and i + 1 < n and text[i + 1] == "(":
            depth += 1
            current.append(text[i:i + 2])
            i += 2
            continue

        if ch == "(" and depth > 0:
            depth += 1
            current.append(ch)
            i += 1
            continue

        if ch == ")" and depth > 0:
            depth -= 1
            current.append(ch)
            i += 1
            continue

        if depth == 0:
            if ch == "#" and not current:
                # Shell comment runs to end of line.
                while i < n and text[i] != "\n":
                    i += 1
                continue
            if ch == "(" and not current:
                operators.append("(")
                tokens.append("(")
                i += 1
                continue
            if ch == ")":
                flush()
                operators.append(")")
                tokens.append(")")
                i += 1
                continue
            two = text[i:i + 2]
            if two in ("&&", "||", ";;"):
                flush()
                operators.append(two)
                tokens.append(two)
                i += 2
                continue
            if ch in ";|&\n":
                flush()
                operators.append(ch)
                tokens.append(ch)
                i += 1
                continue
            if ch.isspace():
                flush()
                i += 1
                continue

        current.append(ch)
        i += 1

    flush()
    return tokens, operators


_OPERATORS = {"&&", "||", ";;", ";", "|", "&", "\n", "(", ")"}


_HEREDOC_START_RE = re.compile(
    r"<<(?P<dash>-?)[ \t]*(?P<quote>['\"]?)(?P<delim>\\?[A-Za-z_][A-Za-z0-9_]*)"
    r"(?P=quote)")

#: `$( … )` and backticks inside an *unquoted* heredoc body. Nested parens are
#: not matched; a body that needs them is rare, and the flag below still fires.
_HEREDOC_SUBSTITUTION_RE = re.compile(r"\$\((?P<paren>[^()]*)\)|`(?P<tick>[^`]*)`")


def _is_quoted_at(line: str, index: int) -> bool:
    """Whether ``line[index]`` sits inside a quoted string."""
    quote = None
    for position, ch in enumerate(line):
        if position >= index:
            break
        if quote:
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
    return quote is not None


def _strip_shell_comment(line: str) -> str:
    """Return *line* up to the first unquoted shell `#` comment."""
    quote = None
    i, n = 0, len(line)
    while i < n:
        ch = line[i]
        if quote == "'":
            if ch == "'":
                quote = None
            i += 1
            continue
        if quote == '"':
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                quote = None
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "#" and (i == 0 or line[i - 1] in " \t;|&({"):
            return line[:i]
        i += 1
    return line


def _heredoc_starts(line: str) -> list:
    """Every heredoc opened on ``line`` as (delimiter, strip_tabs, expands)."""
    code = _strip_shell_comment(line)
    specs = []
    for match in _HEREDOC_START_RE.finditer(code):
        if code[match.start():match.start() + 3] == "<<<":
            continue          # herestring: its word is data on one line
        if _is_quoted_at(code, match.start()):
            continue
        delim = match.group("delim")
        # `<<'EOF'`, `<<"EOF"` and `<<\EOF` all suppress expansion; a bare
        # `<<EOF` body is expanded, so a substitution in it really runs.
        quoted = bool(match.group("quote")) or delim.startswith("\\")
        specs.append((delim.lstrip("\\"), bool(match.group("dash")),
                      not quoted))
    return specs


def _strip_heredocs(text: str) -> tuple:
    """Remove heredoc bodies from ``text``.

    Returns ``(text_without_bodies, bodies, substitutions)``.

    A heredoc body is **data**: `cat <<'EOF' > script.ps1` writes lines, it does
    not run them. Parsing them as commands made every generated script look
    like a chain of unknown programs -- a PowerShell body opening with
    `$apps = …` read as "a command whose name comes from a variable", which is
    the approval prompt that fired on every script the agent wrote. It also
    reported the *contents* of a file as commands, so a body mentioning `rm -rf`
    could be denied although nothing would run it.

    The two ways a body is still live are kept: an unquoted delimiter expands
    `$( … )`, and any body may be piped into a shell (`cat <<EOF | bash`). Both
    are handed back for the caller to analyse.
    """
    if "<<" not in text:
        return text, [], []

    lines = text.split("\n")
    kept: list = []
    bodies: list = []
    substitutions: list = []
    index = 0
    while index < len(lines):
        line = lines[index]
        kept.append(line)
        index += 1
        for delim, strip_tabs, expands in _heredoc_starts(line):
            body: list = []
            while index < len(lines):
                candidate = lines[index]
                probe = candidate.lstrip("\t") if strip_tabs else candidate
                index += 1
                if probe.strip() == delim:
                    break
                body.append(candidate)
            if not body:
                continue
            text_body = "\n".join(body)
            bodies.append(text_body)
            if expands:
                for match in _HEREDOC_SUBSTITUTION_RE.finditer(text_body):
                    inner = match.group("paren") or match.group("tick") or ""
                    if inner.strip():
                        substitutions.append(inner)
    return "\n".join(kept), bodies, substitutions


def _unquote(word: str) -> tuple:
    """Strip quoting and escapes from a word.

    Returns ``(value, had_quoting)``. ``r''m`` becomes ``rm`` — the splice is the
    whole point of the trick, and it disappears the moment quotes are removed.
    """
    out, i, n = [], 0, len(word)
    quote = None
    quoted = False

    while i < n:
        ch = word[i]
        if quote == "'":
            if ch == "'":
                quote = None
            else:
                out.append(ch)
            i += 1
            continue
        if quote == '"':
            if ch == "\\" and i + 1 < n:
                out.append(word[i + 1])
                i += 2
                continue
            if ch == '"':
                quote = None
            else:
                out.append(ch)
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            out.append(word[i + 1])
            quoted = True
            i += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            quoted = True
            i += 1
            continue
        out.append(ch)
        i += 1

    return "".join(out), quoted


def _has_substitution(word: str) -> bool:
    extracted, malformed = _extract_nested_commands(word)
    return bool(extracted) or malformed


def _extract_nested_commands(word: str) -> tuple[list[str], bool]:
    """Extract live command/process substitutions (`$(...)`, `` `...` ``, `<(...)`, `>(...)`).

    Respects single quotes (which suppress all expansion), double quotes (which
    allow `$(...)` and backticks), and nested parentheses. Returns
    ``(inner_commands, malformed)`` where ``malformed`` is True if an unclosed
    substitution was found so callers can fail closed with ``RISK_UNRESOLVED``.
    """
    extracted: list[str] = []
    malformed = False
    i, n = 0, len(word)
    quote = None

    while i < n:
        ch = word[i]
        if quote == "'":
            if ch == "'":
                quote = None
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "'" and quote is None:
            quote = "'"
            i += 1
            continue
        if ch == '"':
            quote = None if quote == '"' else '"'
            i += 1
            continue

        # Arithmetic expansion $(( ... )): scan inside for nested $(...) rather
        # than treating the arithmetic expression itself as a shell command.
        if word[i:i + 3] == "$((":
            i += 3
            continue

        # $( ... ) anywhere outside single quotes; <( ... ) and >( ... ) outside all quotes.
        is_cmd_sub = (ch == "$" and i + 1 < n and word[i + 1] == "(")
        is_proc_sub = (quote is None and ch in ("<", ">") and i + 1 < n and word[i + 1] == "(")
        if is_cmd_sub or is_proc_sub:
            start = i + 2
            j = start
            depth = 1
            inner_q = None
            while j < n and depth > 0:
                c = word[j]
                if inner_q == "'":
                    if c == "'":
                        inner_q = None
                    j += 1
                    continue
                if inner_q == '"':
                    if c == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if c == '"':
                        inner_q = None
                    j += 1
                    continue
                if c == "\\" and j + 1 < n:
                    j += 2
                    continue
                if c in ("'", '"'):
                    inner_q = c
                    j += 1
                    continue
                if c == "(":
                    depth += 1
                elif c == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if depth == 0:
                inner = word[start:j].strip()
                if inner:
                    extracted.append(inner)
                i = j + 1
            else:
                malformed = True
                break
            continue

        # Backtick command substitution `...` outside single quotes.
        if ch == "`":
            start = i + 1
            j = start
            found = False
            while j < n:
                if word[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if word[j] == "`":
                    found = True
                    break
                j += 1
            if found:
                inner = word[start:j].replace("\\`", "`").strip()
                if inner:
                    extracted.append(inner)
                i = j + 1
            else:
                malformed = True
                break
            continue

        i += 1

    return extracted, malformed


def _expand_known(word: str, variables: dict) -> tuple:
    """Substitute variables assigned earlier on the same line.

    Only assignments we actually watched happen are expanded. An unknown variable
    is left in place and reported, because guessing its value would be the same
    mistake as matching the raw string.
    """
    unknown = False

    def replace(match):
        nonlocal unknown
        name = match.group(1) or match.group(2)
        if name in variables:
            return variables[name]
        unknown = True
        return match.group(0)

    return _VAR_RE.sub(replace, word), unknown


def _program_name(word: str) -> str:
    """Resolve a command word to a bare program name.

    ``/bin/rm`` and ``rm`` reach the same binary, so a rule written for one must
    see the other.
    """
    name = word.rsplit("/", 1)[-1]
    return name


def analyze(command: str, *, _depth: int = 0) -> Analysis:
    """Decompose a command line into the commands it will actually run."""
    segments: list = []
    risks: set = set()

    if _depth > 4 or not command or not command.strip():
        return Analysis(segments, risks)

    # Heredoc bodies are data, not commands. Their two live forms come back
    # for analysis below; everything else in them is file content.
    command, heredoc_bodies, heredoc_substitutions = _strip_heredocs(command)

    tokens, _ = _split_tokens(command)

    # Group tokens into segments split by operators, remembering whether the
    # previous operator was a pipe — `… | sh` reads a script from stdin.
    groups: list = []
    current: list = []
    piped_into: list = []
    prev_was_pipe = False

    for token in tokens:
        if token in _OPERATORS:
            if current:
                groups.append(current)
                piped_into.append(prev_was_pipe)
                current = []
            prev_was_pipe = token == "|"
            continue
        current.append(token)
    if current:
        groups.append(current)
        piped_into.append(prev_was_pipe)

    variables: dict = {}

    for group, from_pipe in zip(groups, piped_into):
        words = list(group)

        # Strip shell grouping delimiters (`{ cmd; }`) and bare `!` negation.
        while words and words[0] in ("{", "!"):
            words.pop(0)
        while words and words[-1] == "}":
            words.pop()
        if not words:
            continue

        # Leading VAR=value assignments are environment, not the command.
        nested_payloads: list[str] = []
        while words and _ASSIGNMENT_RE.match(words[0]):
            name, _, value = words[0].partition("=")
            clean, _ = _unquote(value)
            sub_cmds, malformed = _extract_nested_commands(value)
            if sub_cmds or malformed:
                risks.add(RISK_SUBSTITUTION)
                nested_payloads.extend(sub_cmds)
                if malformed:
                    risks.add(RISK_UNRESOLVED)
            else:
                variables[name] = clean
            words.pop(0)

        for payload in nested_payloads:
            if _depth < 4:
                inner = analyze(payload, _depth=_depth + 1)
                segments.extend(inner.segments)
                risks |= inner.risks
            else:
                risks.add(RISK_UNRESOLVED)

        if not words:
            continue

        head_raw = words[0]
        expanded, unknown_var = _expand_known(head_raw, variables)
        head, _ = _unquote(expanded)

        seg_risks = set()
        if head_raw != head and _VAR_RE.search(head_raw):
            seg_risks.add(RISK_INDIRECT)

        head_subs, head_malformed = _extract_nested_commands(expanded)
        if head_subs or head_malformed:
            # The command word is produced by a subshell. Its output is not
            # knowable here, so the honest answer is "unknown", not "harmless".
            seg_risks.add(RISK_SUBSTITUTION)
            seg_risks.add(RISK_UNRESOLVED)
            program = UNRESOLVED
            for sub_cmd in head_subs:
                if _depth < 4:
                    inner = analyze(sub_cmd, _depth=_depth + 1)
                    segments.extend(inner.segments)
                    risks |= inner.risks
        elif unknown_var:
            seg_risks.add(RISK_INDIRECT)
            seg_risks.add(RISK_UNRESOLVED)
            program = UNRESOLVED
        else:
            program = _program_name(head)

        rest = []
        arg_subs: list[str] = []
        for word in words[1:]:
            expanded_word, _ = _expand_known(word, variables)
            sub_cmds, sub_malformed = _extract_nested_commands(expanded_word)
            if sub_cmds or sub_malformed:
                seg_risks.add(RISK_SUBSTITUTION)
                if sub_malformed:
                    seg_risks.add(RISK_UNRESOLVED)
                arg_subs.extend(sub_cmds)
                rest.append(expanded_word)
                continue
            clean, _ = _unquote(expanded_word)
            rest.append(clean)

        canonical = " ".join([program if program != UNRESOLVED else head] + rest).strip()

        segments.append(Segment(raw=" ".join(group), command=canonical,
                                program=program, risks=seg_risks))
        risks |= seg_risks

        # Recursively analyse every command/process substitution in arguments so
        # `echo $(rm -rf /)` and `cat <(rm -rf /)` surface the inner command.
        for sub_cmd in arg_subs:
            if _depth < 4:
                inner = analyze(sub_cmd, _depth=_depth + 1)
                segments.extend(inner.segments)
                risks |= inner.risks
            else:
                risks.add(RISK_UNRESOLVED)

        # ── Look inside shell wrappers ──────────────────────────────────────
        payloads: list = []

        if program in _SHELL_WRAPPERS:
            for idx, word in enumerate(rest):
                if _is_wrapper_string_flag(word) and idx + 1 < len(rest):
                    payloads.append(rest[idx + 1])
                    break



        if program == "eval" and rest:
            payloads.append(" ".join(rest))

        if program in _TRANSPARENT_PREFIXES:
            prefix_payload = _prefix_payload(program, rest)
            if prefix_payload:
                payloads.append(prefix_payload)

        if from_pipe and program in _STDIN_SHELLS:
            # The script arrives on stdin. The producing segment was analysed on
            # its own; flagging the wrapper is what stops it being laundered.
            seg_risks.add(RISK_WRAPPER)
            risks.add(RISK_WRAPPER)

        for payload in payloads:
            if not payload:
                continue
            risks.add(RISK_WRAPPER)
            inner = analyze(payload, _depth=_depth + 1)
            segments.extend(inner.segments)
            risks |= inner.risks

    # `$( … )` inside an unquoted heredoc body runs when the body is written.
    for substitution in heredoc_substitutions:
        risks.add(RISK_SUBSTITUTION)
        if _depth < 4:
            inner = analyze(substitution, _depth=_depth + 1)
            segments.extend(inner.segments)
            risks |= inner.risks

    # `cat <<EOF | bash` -- there the body is the script after all.
    if heredoc_bodies and _depth < 4 and any(
            s.program in _STDIN_SHELLS for s in segments):
        risks.add(RISK_WRAPPER)
        for body in heredoc_bodies:
            inner = analyze(body, _depth=_depth + 1)
            segments.extend(inner.segments)
            risks |= inner.risks

    # A quoted string that is itself a command, piped into a shell, only becomes
    # visible once we treat the producer's literal argument as a script.
    if any(s.program in _STDIN_SHELLS for s in segments) and _depth < 4:
        for seg in list(segments):
            if seg.program in ("echo", "printf", "cat"):
                payload = seg.command.split(" ", 1)[1] if " " in seg.command else ""
                if payload:
                    inner = analyze(payload, _depth=_depth + 1)
                    segments.extend(inner.segments)
                    risks |= inner.risks

    return Analysis(segments, risks)


def effective_commands(command: str) -> list:
    """Canonical command strings a policy should match, including the original.

    The original is kept because existing rules were written against it, and a
    canonicalisation bug must not be able to *remove* a match that used to work.
    """
    analysis = analyze(command)
    out = [command.strip()]
    for candidate in analysis.commands:
        if candidate and candidate not in out:
            out.append(candidate)
    return out


def obfuscation_risks(command: str) -> set:
    return analyze(command).risks
