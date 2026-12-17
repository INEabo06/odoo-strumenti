#!/usr/bin/env python3
"""Hook PreToolUse: impedisce di indebolire i test solo per farli passare.

Legge da stdin il JSON dell'hook (Edit, MultiEdit, Write, Bash) e risponde con una decisione:
  - deny : skip/xfail aggiunti, asserzioni banali (assertTrue(True)), eccezioni ingoiate nei test;
  - ask  : asserzioni tolte, commentate o cambiate (valori attesi, tolleranze, eccezioni attese),
           test eliminati, import tolti da tests/__init__.py, sed/rm/mv su file di test da shell;
  - niente: tutto il resto (anche aggiungere test e asserzioni nuove, e creare da shell file di test che non
           esistono o sono vuoti, come il tests/__init__.py di un modulo nuovo). Da shell si guarda ogni comando
           (;, &&, |, a capo) per sé: un sed su un altro file accanto a un test solo eseguito non conta.
Ogni errore interno lascia passare l'azione: un hook rotto non deve bloccare il lavoro.
Compatibile con Python 3.9.
"""
import json
import os
import re
import sys
import time
from collections import Counter

TEST_DIR = re.compile(r"(^|/)(tests?|__tests__)/")
TEST_FILE = re.compile(r"(^|/)(test_[^/]*\.py|[^/]*_test\.py|conftest\.py|[^/]*\.(test|spec)\.[cm]?[jt]sx?)$")

ASSERT_START = re.compile(r"(?:^|[^\w.])(?:self\.)?assert\w*\b|\bexpect\s*\(|\.should\b")
TEST_DEF = re.compile(r"^\s*(?:async\s+)?def\s+test\w*|^\s*(?:it|test)\s*\(", re.M)

SKIP = re.compile(
    r"@unittest\.(?:skip\w*|expectedFailure)|\bself\.skipTest\s*\(|\bpytest\.(?:mark\.(?:skip\w*|xfail)|skip|xfail)\b"
    r"|@skip\w*\b|\b(?:it|test|describe|QUnit)\.skip\s*\(|\b(?:xit|xdescribe|xtest)\s*\(")
TRIVIAL = re.compile(
    r"assertTrue\(\s*True\s*\)|assertFalse\(\s*False\s*\)|^\s*assert\s+True\s*$|assertEqual\(\s*(\w+)\s*,\s*\1\s*\)"
    r"|expect\(\s*true\s*\)\.toBe\(\s*true\s*\)", re.M)
SWALLOW = re.compile(r"except[^\n:]*:[ \t]*\n?[ \t]*(?:pass|\.\.\.|continue)\b")

CMD_TEST_PATH = re.compile(
    r"(?:^|[\s/'\"=])(?:tests?/|test_\w+\.py|[\w-]+_test\.py|[\w-]+\.(?:test|spec)\.\w+)|/tests?(?:\s|$|['\"])")
CMD_DESTRUCTIVE = re.compile(
    r"(?:^|[\s;&|])(?:rm|mv|truncate|tee|dd)\s|\bsed\s+(?:-\w*i\w*|--in-place)\b|\bperl\s+-\w*i\w*\b"
    r"|\bgit\s+(?:checkout|restore|rm)\b|(?:^|[^>])>\s*\S*tests?/")


HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2\s*(?=\n|$)", re.S)
REDIRECT = re.compile(r"(?<![>&\d])\d?>(?!>|&)\s*(['\"]?)([^\s;&|'\"]+)\1")


def segments(command):
    """Il comando diviso nei singoli comandi (;, &&, ||, |, a capo), senza i corpi degli heredoc."""
    command = HEREDOC.sub(lambda m: m.group(0).split("\n", 1)[0], command)
    return [s for s in re.split(r"\n|;|&&|\|\|?", command) if s.strip()]


def _existing_content(path, cwd):
    full = path if os.path.isabs(path) else os.path.join(cwd or os.getcwd(), path)
    try:
        return os.path.getsize(full) > 0
    except OSError:
        return False


def risky_segment(seg, cwd):
    """Un singolo comando che cambia o cancella un file di test. Creare un file di test nuovo (o vuoto) con `>` va bene."""
    if not CMD_TEST_PATH.search(seg):
        return False
    targets = [m.group(2) for m in REDIRECT.finditer(seg)]
    rest = REDIRECT.sub(" ", seg)
    if CMD_DESTRUCTIVE.search(rest) and CMD_TEST_PATH.search(rest):
        return True
    return any(is_test_path(t) and _existing_content(t, cwd) for t in targets)


def is_test_path(path):
    path = (path or "").replace("\\", "/")
    return bool(TEST_DIR.search(path) or TEST_FILE.search(path))


def statements(text):
    """Le istruzioni di asserzione del testo, normalizzate (anche su più righe)."""
    lines = text.split("\n")
    found = []
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if stripped and not stripped.startswith(("#", "//", "*", "/*")) and ASSERT_START.search(stripped):
            chunk = [stripped]
            depth = _depth(stripped)
            while depth > 0 and i + 1 < len(lines):
                i += 1
                chunk.append(lines[i].strip())
                depth += _depth(lines[i])
            found.append(re.sub(r"\s+", " ", " ".join(chunk)))
        i += 1
    return found


def _depth(line):
    depth, quote = 0, None
    for ch in line:
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
    return depth


LITERAL = re.compile(r"""(?:'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"|\b\d+(?:[.,:]\d+)*\b)""")


def code_lines(text):
    """Righe di codice (senza commenti) e senza quelle di asserzione, già coperte da statements()."""
    out = []
    for line in text.split("\n"):
        code = re.sub(r"\s+#.*$|^\s*#.*$|^\s*//.*$", "", line).strip()
        if code and not ASSERT_START.search(code):
            out.append(code)
    return out


def changed_values(old, new):
    """Righe identiche a meno dei valori (numeri/stringhe): es. `expected = 480` -> `expected = 450`."""
    before, after = Counter(code_lines(old)), Counter(code_lines(new))
    removed, added = list((before - after).elements()), list((after - before).elements())
    shape = lambda line: LITERAL.sub("#", line)
    pairs = []
    for r in removed:
        for a in list(added):
            if shape(r) == shape(a) and r != a and LITERAL.search(r):
                pairs.append((r, a))
                added.remove(a)
                break
    return pairs


def count(regex, text):
    return len(regex.findall(text))


def short(text, size=160):
    return text if len(text) <= size else text[:size] + "…"


def analyse(old, new, path):
    """Restituisce (decisione, motivo) oppure None."""
    deny = []
    if count(SKIP, new) > count(SKIP, old):
        deny.append("aggiunto un skip/xfail (il test non gira più)")
    if count(TRIVIAL, new) > count(TRIVIAL, old):
        deny.append("aggiunta un'asserzione banale che passa sempre")
    if count(SWALLOW, new) > count(SWALLOW, old):
        deny.append("aggiunto un try/except che ingoia l'errore")
    if deny:
        return "deny", (
            "Modifica a un file di test bloccata (%s): %s. Non si indeboliscono i test per farli passare: "
            "correggi il codice. Se il test è davvero obsoleto, spiega all'utente perché e chiedigli cosa fare."
            % (path, "; ".join(deny)))

    problems = []
    if path.replace("\\", "/").endswith("/__init__.py"):
        gone = [l.strip() for l in old.split("\n") if re.match(r"\s*(from\s+\S+\s+)?import\s+", l)
                and l.strip() not in {m.strip() for m in new.split("\n")}]
        if gone:
            problems.append("import tolti da tests/__init__.py (questi test non verrebbero più eseguiti): "
                            + "; ".join(gone[:5]))
    else:
        before, after = Counter(statements(old)), Counter(statements(new))
        removed, added = list((before - after).elements()), list((after - before).elements())
        if removed and added:
            problems.append("asserzioni cambiate:\n" + "\n".join(
                "  - %s\n  + %s" % (short(r), short(a)) for r, a in zip(removed, added)))
            extra = removed[len(added):]
            if extra:
                problems.append("asserzioni tolte: " + "; ".join(short(e, 100) for e in extra))
        elif removed:
            problems.append("asserzioni tolte o commentate: " + "; ".join(short(r, 100) for r in removed[:5]))
        pairs = changed_values(old, new)
        if pairs:
            problems.append("valori cambiati (dati o risultati attesi):\n" + "\n".join(
                "  - %s\n  + %s" % (short(r), short(a)) for r, a in pairs[:6]))
        if len(TEST_DEF.findall(new)) < len(TEST_DEF.findall(old)):
            problems.append("meno test di prima (un test è stato eliminato o rinominato)")
    if problems:
        return "ask", ("Modifica a un file di test (%s) che potrebbe indebolirlo.\n%s\n"
                       "Conferma solo se il test è sbagliato o obsoleto e il codice è giusto; "
                       "se il codice è sbagliato, si corregge il codice." % (path, "\n".join(problems)))
    return None


def current_content(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


ALLOW_FILE = os.path.expanduser("~/.claude/hooks/allow_test_edit")
ALLOW_SECONDS = 600
NO_ONE_TO_ASK = ("auto", "bypassPermissions", "dontAsk")


def finalize(result, payload):
    """Dove nessuno può rispondere a una domanda (modalità auto), il "chiedi" diventa un blocco.
    Il via libera lo dà solo l'utente: `touch ~/.claude/hooks/allow_test_edit` (vale 10 minuti)."""
    if not result or result[0] != "ask":
        return result
    allow = os.environ.get("GUARD_TESTS_ALLOW_FILE", ALLOW_FILE)
    try:
        if time.time() - os.path.getmtime(allow) < ALLOW_SECONDS:
            return None
    except OSError:
        pass
    if payload.get("permission_mode") in NO_ONE_TO_ASK:
        return "deny", (result[1] + "\nNessuno può confermare in questa modalità: spiega all'utente in chat cosa vuoi cambiare e perché. "
                        "Se è d'accordo, il via libera lo dà lui da terminale con `touch ~/.claude/hooks/allow_test_edit` "
                        "(vale 10 minuti): non crearlo tu.")
    return result


def decide(payload):
    tool = payload.get("tool_name")
    data = payload.get("tool_input") or {}
    if tool == "Bash":
        command = data.get("command") or ""
        if any(risky_segment(s, payload.get("cwd")) for s in segments(command)):
            return "ask", ("Il comando modifica o elimina file di test da shell: %s\n"
                           "I test non si indeboliscono per farli passare; conferma solo se è voluto."
                           % short(command, 200))
        return None
    path = data.get("file_path") or ""
    if tool not in ("Edit", "MultiEdit", "Write") or not is_test_path(path):
        return None
    if tool == "Edit":
        return analyse(data.get("old_string") or "", data.get("new_string") or "", path)
    if tool == "MultiEdit":
        edits = data.get("edits") or []
        old = "\n".join(e.get("old_string") or "" for e in edits)
        new = "\n".join(e.get("new_string") or "" for e in edits)
        return analyse(old, new, path)
    existing = current_content(path)          # Write: si confronta con il file com'è ora
    if existing is None:
        return None                           # file nuovo
    return analyse(existing, data.get("content") or "", path)


def main():
    try:
        payload = json.load(sys.stdin)
        result = finalize(decide(payload), payload)
    except Exception:                         # un hook rotto non deve bloccare il lavoro
        return 0
    if result:
        decision, reason = result
        json.dump({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                          "permissionDecisionReason": reason}}, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
