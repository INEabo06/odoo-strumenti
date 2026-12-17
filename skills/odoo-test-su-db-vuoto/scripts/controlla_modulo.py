#!/usr/bin/env python3
"""Controlli automatici sul codice di un modulo Odoo 18, senza database (meno di un secondo).

Uso: controlla_modulo.py <cartella del modulo> [<altra cartella> ...]
Esito: 0 nessun problema, 1 almeno un ERRORE, 2 solo AVVISI. Ogni riga: livello, file:riga, problema, correzione.
Ogni controllo è verificato sul sorgente di Odoo 18; si aggiunge un controllo (non una regola scritta) quando un errore
riconoscibile dal testo si ripresenta.
"""
import ast
import csv
import os
import re
import sys

SKIP_DIRS = {"__pycache__", "static", "i18n", ".git", "node_modules"}


def files(root, ext):
    for cur, dirs, names in os.walk(root):
        # una sottocartella con il suo __manifest__.py è un altro modulo: non fa parte di questo
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not os.path.isfile(os.path.join(cur, d, "__manifest__.py"))]
        for n in names:
            if n.endswith(ext):
                yield os.path.join(cur, n)


def read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return ""


IMPORT_STMT = re.compile(r"^\s*(?:from\s+[\w.]+\s*)?import\s*(?:\([^)]*\)|[^\n]*)", re.M)


def import_text(texts):
    """Solo le istruzioni di import (anche quelle tra parentesi su più righe) dei testi dati."""
    return "\n".join(m.group(0) for t in texts for m in IMPORT_STMT.finditer(re.sub(r"#[^\n]*", "", t)))


def line_of(text, pos):
    return text.count("\n", 0, pos) + 1


# (regex, livello, problema, correzione) sul testo Python fuori da tests/
PY_PATTERNS = [
    (r"\bgroup_operator\s*=", "AVVISO", "group_operator è deprecato in Odoo 18", "usa aggregator="),
    (r"^\s*def\s+name_get\s*\(", "ERRORE", "name_get non viene più chiamato (Odoo 17+): il nome mostrato non cambia",
     "definisci _compute_display_name"),
    (r"\.check_access_rights\s*\(|\.check_access_rule\s*\(", "AVVISO", "check_access_rights/_rule deprecati in Odoo 18",
     "usa record.check_access('write') o has_access"),
    (r"\._filter_access_rules\s*\(", "AVVISO", "_filter_access_rules deprecato in Odoo 18", "usa _filtered_access('read')"),
    (r"\btrack_visibility\s*=", "ERRORE", "track_visibility non esiste più", "usa tracking=True"),
    (r"@api\.(multi|one)\b", "ERRORE", "@api.multi/@api.one non esistono più", "togli il decoratore"),
]
XML_PATTERNS = [
    (r"<tree[\s>]", "ERRORE", "<tree> blocca l'installazione in Odoo 18", "usa <list>"),
    (r"\s(attrs|states)\s*=\s*[\"']", "ERRORE", "attrs/states bloccano l'installazione (Odoo 17+)",
     "usa invisible=/readonly=/required= con un'espressione"),
]


def check_module(mod):
    out = []
    add = lambda lvl, path, ln, msg, fix: out.append((lvl, "%s:%s" % (os.path.relpath(path, mod), ln), msg, fix))
    manifest_path = os.path.join(mod, "__manifest__.py")
    try:
        manifest = ast.literal_eval(read(manifest_path))
    except Exception:
        add("ERRORE", manifest_path, 1, "__manifest__.py non leggibile", "deve essere un dizionario Python")
        return out
    if "license" not in manifest:
        add("AVVISO", manifest_path, 1, "manca 'license' nel manifest", "aggiungi 'license': 'LGPL-3' (o quella giusta)")
    listed = set(manifest.get("data", [])) | set(manifest.get("demo", []))
    for rel in sorted(listed):
        if not os.path.isfile(os.path.join(mod, rel)):
            add("ERRORE", manifest_path, 1, "file elencato nel manifest ma assente: %s" % rel, "correggi il percorso")
    for path in list(files(mod, ".xml")) + list(files(mod, ".csv")):
        rel = os.path.relpath(path, mod)
        top = rel.split(os.sep)[0]
        if top in ("views", "security") and rel not in listed and os.path.basename(rel) not in read(manifest_path):
            add("AVVISO", path, 1, "file non elencato in 'data' del manifest: non viene caricato", "aggiungilo al manifest")

    # Python
    models, stored_computes, depends, defined = {}, [], set(), set()
    for path in files(mod, ".py"):
        text = read(path)
        in_tests = os.sep + "tests" + os.sep in path
        if not in_tests:
            for rx, lvl, msg, fix in PY_PATTERNS:
                for m in re.finditer(rx, text, re.M):
                    add(lvl, path, line_of(text, m.start()), msg, fix)
            for block in re.split(r"(?=^class\s)", text, flags=re.M):
                base = re.search(r"^class\s+\w+\(\s*models\.(Model|TransientModel|AbstractModel)\s*\)", block, re.M)
                name = re.search(r"""^\s*_name\s*=\s*['"]([\w.]+)['"]""", block, re.M)
                inherit = re.search(r"^\s*_inherit\s*=\s*(\[[^\]]*\]|['\"][\w.]+['\"])", block, re.M)
                inherits = re.findall(r"[\w.]+", inherit.group(1)) if inherit else []
                if re.search(r"^\s*_inherit\s*=\s*_name\b", block, re.M) and name:
                    inherits.append(name.group(1))
                if base and name and base.group(1) != "AbstractModel" and name.group(1) not in inherits:
                    models[name.group(1)] = (path, line_of(text, text.find(block) + name.start()))
                if base and base.group(1) == "AbstractModel":
                    continue
                for m in re.finditer(r"(\w+)\s*=\s*fields\.\w+\((?:[^()]|\([^()]*\))*?compute\s*=\s*['\"](\w+)['\"]"
                                     r"(?:[^()]|\([^()]*\))*?\)", block, re.S):
                    if re.search(r"store\s*=\s*True", m.group(0)):
                        stored_computes.append((m.group(1), m.group(2), path, line_of(text, text.find(block) + m.start())))
            for m in re.finditer(r"@api\.depends\((?:[^()]|\([^()]*\))*\)\s*\n(?:\s*@[^\n]*\n)*\s*def\s+(\w+)", text):
                depends.add(m.group(1))
            defined.update(re.findall(r"^\s+def\s+(\w+)\s*\(", text, re.M))
    for field, method, path, ln in stored_computes:
        if method in defined and method not in depends:
            add("AVVISO", path, ln, "campo calcolato memorizzato '%s' senza @api.depends su %s: non si ricalcola mai" % (field, method),
                "aggiungi @api.depends(...) con i campi da cui dipende")

    # permessi: ogni modello (non astratto) deve avere almeno una riga in ir.model.access.csv
    acl = set()
    for path in files(mod, ".csv"):
        if os.path.basename(path) == "ir.model.access.csv":
            for row in csv.DictReader(read(path).splitlines()):
                acl.add((row.get("model_id:id") or row.get("model_id/id") or "").split(".")[-1])
    for path in files(mod, ".xml"):
        text = read(path)
        for rec in re.finditer(r'<record[^>]*model=["\']ir\.model\.access["\'].*?</record>', text, re.S):
            ref = re.search(r'name=["\']model_id["\'][^>]*ref=["\']([\w.]+)["\']', rec.group(0))
            if ref:
                acl.add(ref.group(1).split(".")[-1])
    for name, (path, ln) in sorted(models.items()):
        if "model_" + name.replace(".", "_") not in acl:
            add("ERRORE", path, ln, "il modello %s non ha righe in ir.model.access.csv: nessun utente può usarlo" % name,
                "aggiungi access_%s,...,model_%s,<gruppo>,1,1,1,0" % (name.replace(".", "_"), name.replace(".", "_")))

    # XML
    for path in files(mod, ".xml"):
        text = read(path)
        for rx, lvl, msg, fix in XML_PATTERNS:
            for m in re.finditer(rx, text):
                add(lvl, path, line_of(text, m.start()), msg, fix)

    # codice non importato: un file con modelli o controller che nessun file del modulo importa non viene mai caricato
    if not os.path.isfile(os.path.join(mod, "__init__.py")):
        add("ERRORE", manifest_path, 1, "manca __init__.py nella cartella del modulo", "crealo e importa models/ ecc.")
    sources = {p: read(p) for p in files(mod, ".py") if os.sep + "tests" + os.sep not in p}
    all_imports = import_text(sources.values())
    loads = re.compile(r"^class\s+\w+\(\s*(models\.(Model|TransientModel|AbstractModel)|http\.Controller)", re.M)
    for path, text in sorted(sources.items()):
        name = os.path.splitext(os.path.basename(path))[0]
        if name == "__init__" or not loads.search(text):
            continue
        chain = os.path.relpath(path, mod)[:-3].split(os.sep)          # es. models/noleggio -> [models, noleggio]
        missing = [part for part in chain if not re.search(r"\b%s\b" % re.escape(part), all_imports)]
        if missing:
            add("ERRORE", path, 1, "il file definisce modelli/controller ma '%s' non è importato da nessun __init__.py: "
                "non viene mai caricato" % missing[0], "aggiungi 'from . import %s' nell'__init__.py della cartella" % missing[0])

    # test non importati: Odoo esegue solo i file importati in tests/__init__.py
    tests_dir = os.path.join(mod, "tests")
    if os.path.isdir(tests_dir):
        init = import_text(read(os.path.join(tests_dir, n)) for n in os.listdir(tests_dir) if n.endswith(".py"))
        for n in sorted(os.listdir(tests_dir)):
            if n.startswith("test_") and n.endswith(".py") and not re.search(r"\b%s\b" % re.escape(n[:-3]), init):
                add("ERRORE", os.path.join(tests_dir, n), 1, "file di test non importato in tests/__init__.py: non gira mai",
                    "aggiungi 'from . import %s'" % n[:-3])
    return out


def main(argv):
    if not argv:
        print(__doc__.strip(), file=sys.stderr)
        return 64
    worst = 0
    for mod in argv:
        if not os.path.isfile(os.path.join(mod, "__manifest__.py")):
            print("non è un modulo Odoo (manca __manifest__.py): %s" % mod, file=sys.stderr)
            return 64
        found = check_module(os.path.abspath(mod))
        for lvl, where, msg, fix in found:
            print("%s %s: %s -> %s" % (lvl, where, msg, fix))
        if any(f[0] == "ERRORE" for f in found):
            worst = 1
        elif found and worst == 0:
            worst = 2
    return worst


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
