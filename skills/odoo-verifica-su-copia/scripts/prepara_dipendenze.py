#!/usr/bin/env python3
"""Prepara un Odoo 18 per un database: trova moduli e librerie che mancano e li installa.

Uso: prepara_dipendenze.py -d DB [-c CONF] [--solo-controllo] [--escludi PREFISSO ...]

1. Moduli installati nel database ma senza codice nell'addons-path:
   - cercati prima nelle cartelle locali dell'istanza (dentro la radice Odoo) e aggiunti all'addons-path;
   - poi scaricati da PyPI (pacchetti OCA odoo-addon-<modulo> 18.0) in <radice>/addons/pypi-oca;
   - enterprise (licenza OEEL) ed esclusi (--escludi, es. i prefissi dei tuoi moduli privati): solo segnalati, mai scaricati.
2. Librerie Python di external_dependencies dei moduli installati: controllate come fa Odoo e
   installate con pip nel Python dell'istanza. Programmi (bin) mancanti: solo segnalati.
Con -c il file di configurazione viene aggiornato (copia .bak prima); senza, stampa l'--addons-path da usare.
Legge il database, non lo scrive. Uscita 0 = tutto a posto, 1 = resta qualcosa da fare a mano, 64 = uso errato.
Radice Odoo: cartella con odoo-bin o odoo/odoo-bin, cercata dalla cartella corrente o ODOO_ROOT. Python: ODOO_PYTHON o .venv.
"""
import argparse
import ast
import configparser
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

REQ_PYPI = ".requisiti_pypi.txt"  # librerie dichiarate nel wheel di un modulo scaricato
SALTA = {".git", "node_modules", ".venv", "venv", "__pycache__", "static", "data", "backups", "filestore"}

CHECK = r"""
import importlib, importlib.metadata, json, re, sys
try:
    from packaging.requirements import Requirement
except ImportError:  # come Odoo: senza packaging solo nomi semplici
    class Requirement:
        def __init__(self, dep):
            if not re.fullmatch(r"[\w\-]+", dep):
                raise ValueError("serve il pacchetto packaging per leggere la versione")
            self.name, self.marker, self.specifier = dep, None, None
out = {}
for dep in json.load(sys.stdin):
    try:
        req = Requirement(dep)
    except Exception as e:
        out[dep] = "specifica non valida: %s" % e; continue
    if req.marker and not req.marker.evaluate():
        continue
    try:
        v = importlib.metadata.version(req.name)
    except importlib.metadata.PackageNotFoundError:
        try:
            importlib.import_module(dep); continue
        except Exception:
            out[dep] = "non installata"; continue
    if req.specifier and not req.specifier.contains(v):
        out[dep] = "versione %s non compatibile" % v
print(json.dumps(out))
"""


def trova_radice():
    r = os.environ.get("ODOO_ROOT")
    if r:
        return os.path.abspath(r)
    d = os.getcwd()
    while d != "/":
        if os.path.isfile(os.path.join(d, "odoo", "odoo-bin")) or os.path.isfile(os.path.join(d, "odoo-bin")):
            return d
        d = os.path.dirname(d)
    sys.exit("radice Odoo non trovata: imposta ODOO_ROOT")


def sorgente_odoo(radice):
    """Cartella con odoo-bin: <radice>/odoo (Odoo in una sotto-cartella) o la radice stessa (clone standard)."""
    for d in (os.path.join(radice, "odoo"), radice):
        if os.path.isfile(os.path.join(d, "odoo-bin")):
            return d
    sys.exit("odoo-bin non trovato in %s né in %s/odoo" % (radice, radice))


def leggi_manifest(path):
    try:
        with open(os.path.join(path, "__manifest__.py"), encoding="utf-8") as f:
            return ast.literal_eval(f.read())
    except Exception:
        return None


def moduli_in(cartella):
    out = {}
    if os.path.isdir(cartella):
        for n in os.listdir(cartella):
            p = os.path.join(cartella, n)
            if os.path.isfile(os.path.join(p, "__manifest__.py")):
                out[n] = p
    return out


def versione_18(man):
    v = str((man or {}).get("version", ""))
    return len(v.split(".")) < 5 or v.startswith("18.0.")


def indice_locale(radice):
    """{modulo: [cartelle addons]} per i moduli 18.0 dentro la radice Odoo (profondità 4), letto una volta sola."""
    idx = {}
    for d, sub, files in os.walk(radice):
        if "__manifest__.py" in files:
            sub[:] = []
            man = leggi_manifest(d)
            if man is not None and versione_18(man):
                idx.setdefault(os.path.basename(d), []).append(os.path.dirname(os.path.abspath(d)))
            continue
        if d.count(os.sep) - radice.count(os.sep) >= 4:
            sub[:] = []
        sub[:] = [x for x in sub if x not in SALTA and not x.startswith(".")]
    return idx


def scarica_pypi(nome, py, dest):
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run([py, "-m", "pip", "download", "-q", "--no-deps", "--only-binary=:all:", "-d", tmp,
                            "odoo-addon-%s>=18.0,<18.1" % nome], capture_output=True, text=True)
        whl = [f for f in os.listdir(tmp) if f.endswith(".whl")]
        if r.returncode or not whl:
            return None
        pref = "odoo/addons/%s/" % nome
        with zipfile.ZipFile(os.path.join(tmp, whl[0])) as z:
            membri = [m for m in z.namelist() if m.startswith(pref)]
            if not membri:
                return None
            # le librerie Python dei moduli OCA stanno nei metadati del wheel, non nel manifest
            meta = next((m for m in z.namelist() if m.endswith(".dist-info/METADATA")), None)
            reqs = []
            for riga in (z.read(meta).decode("utf-8", "replace").splitlines() if meta else []):
                if riga.startswith("Requires-Dist:"):
                    dep = riga.split(":", 1)[1].strip()
                    if not re.match(r"odoo([-_]addon|\b)", dep, re.I):
                        reqs.append(dep)
            for m in membri:
                if m.endswith("/"):
                    continue
                out = os.path.join(dest, m[len("odoo/addons/"):])
                os.makedirs(os.path.dirname(out), exist_ok=True)
                with z.open(m) as s, open(out, "wb") as t:
                    shutil.copyfileobj(s, t)
        if reqs:
            with open(os.path.join(dest, nome, REQ_PYPI), "w") as f:
                f.write("\n".join(reqs) + "\n")
        return whl[0]


def scrivi_conf(conf, percorsi):
    with open(conf, encoding="utf-8") as f:
        testo = f.read()
    blocco = "addons_path = \n" + "".join("\t%s,\n" % p for p in percorsi[:-1]) + "\t%s\n" % percorsi[-1]
    nuovo, n = re.subn(r"^addons_path\s*=.*?(?=^\S|\Z)", blocco, testo, count=1, flags=re.M | re.S)
    if not n:
        nuovo = re.sub(r"^\[options\]\s*\n", "[options]\n" + blocco, testo, count=1, flags=re.M)
    bak = "%s.bak-%s" % (conf, datetime.datetime.now().strftime("%Y%m%d-%H%M"))
    shutil.copy2(conf, bak)
    with open(conf, "w", encoding="utf-8") as f:
        f.write(nuovo)
    return bak


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-d", "--db", required=True)
    ap.add_argument("-c", "--conf")
    ap.add_argument("--solo-controllo", action="store_true", help="elenca soltanto, non installa e non scrive il conf")
    ap.add_argument("--escludi", action="append", help="prefisso di moduli da non procurare mai (es. i tuoi moduli privati); ripetibile")
    a = ap.parse_args()
    escludi = tuple(a.escludi or [])
    radice = trova_radice()
    odoo_dir = sorgente_odoo(radice)
    py = os.environ.get("ODOO_PYTHON") or os.path.join(radice, ".venv", "bin", "python")
    if not os.access(py, os.X_OK):
        py = shutil.which("python3")

    cfg = configparser.ConfigParser(interpolation=None)
    if a.conf:
        if not os.path.isfile(a.conf):
            sys.exit("file conf non trovato: %s" % a.conf)
        cfg.read(a.conf)
    opt = cfg["options"] if cfg.has_section("options") else {}
    percorsi = [os.path.abspath(p.strip()) for p in (opt.get("addons_path") or "").replace("\n", "").split(",") if p.strip()]
    if not percorsi:
        percorsi = list(dict.fromkeys([os.path.join(odoo_dir, "addons"), os.path.join(radice, "addons")]))

    env = dict(os.environ)
    for k, v in (("db_host", "PGHOST"), ("db_port", "PGPORT"), ("db_user", "PGUSER"), ("db_password", "PGPASSWORD")):
        if opt.get(k) not in (None, "", "False"):
            env[v] = opt.get(k)
    q = ("select name, coalesce(license,''), coalesce(author,'') from ir_module_module "
         "where state in ('installed','to upgrade','to install') order by name")
    r = subprocess.run(["psql", "-X", "-At", "-F", "\t", "-d", a.db, "-c", q], capture_output=True, text=True, env=env)
    if r.returncode:
        sys.exit("lettura del database '%s' fallita: %s" % (a.db, r.stderr.strip()))
    installati = {}
    for riga in r.stdout.splitlines():
        nome, lic, aut = (riga.split("\t") + ["", ""])[:3]
        installati[nome] = (lic, aut)

    def disponibili():
        disp = moduli_in(os.path.join(odoo_dir, "odoo", "addons"))
        for p in percorsi:
            for n, path in moduli_in(p).items():
                disp.setdefault(n, path)
        return disp

    disp = disponibili()
    mancanti = sorted(set(installati) - set(disp))
    print("Database %s: %d moduli installati, %d senza codice nell'addons-path" % (a.db, len(installati), len(mancanti)))

    a_mano, aggiunti, scaricati, locale, esclusi, enterprise = [], [], [], {}, [], []
    dir_pypi = os.path.join(radice, "addons", "pypi-oca")
    idx = indice_locale(radice) if mancanti else {}
    for nome in mancanti:
        lic, aut = installati[nome]
        if nome.startswith(escludi):
            esclusi.append(nome)
            continue
        locali = [d for d in idx.get(nome, []) if d not in percorsi]
        if locali:
            dove = next((d for d in locali if d in aggiunti), locali[0])
            if dove not in aggiunti:
                aggiunti.append(dove)
            locale.setdefault(dove, []).append(nome)
            continue
        if lic.startswith("OEEL") or (aut.startswith("Odoo S.A") and lic not in ("LGPL-3", "")):
            enterprise.append(nome)
            continue
        if a.solo_controllo:
            a_mano.append("%s: da scaricare (PyPI odoo-addon-%s, autore %s)" % (nome, nome, aut or "?"))
            continue
        os.makedirs(dir_pypi, exist_ok=True)
        whl = scarica_pypi(nome, py, dir_pypi)
        if whl:
            scaricati.append(nome)
            print("  %s: scaricato da PyPI (%s) in %s" % (nome, whl, dir_pypi))
        else:
            a_mano.append("%s: non trovato né in locale né su PyPI (autore %s)" % (nome, aut or "?"))
    if scaricati and dir_pypi not in percorsi + aggiunti:
        aggiunti.append(dir_pypi)

    elenco = lambda n: ", ".join(n[:8]) + (" e altri %d" % (len(n) - 8) if len(n) > 8 else "")
    if enterprise:
        a_mano.append("%d moduli enterprise (licenza OEEL), serve il repository enterprise 18.0: %s"
                      % (len(enterprise), elenco(enterprise)))
    if esclusi:
        a_mano.append("%d moduli esclusi (%s), da procurare a mano: %s" % (len(esclusi), "/".join(escludi), elenco(esclusi)))
    for dove, nomi in locale.items():
        print("  %d in %s: %s" % (len(nomi), dove, elenco(nomi)))
    nuovi = percorsi + [p for p in dict.fromkeys(aggiunti) if p not in percorsi]
    if aggiunti and not a.solo_controllo:
        percorsi = nuovi
        if a.conf:
            bak = scrivi_conf(a.conf, percorsi)
            print("  addons-path aggiornato in %s (copia: %s)" % (a.conf, bak))
        else:
            print("  usa: --addons-path=%s" % ",".join(percorsi))
    elif aggiunti:
        a_mano.append("addons-path da aggiornare: %s" % ",".join(nuovi))
        percorsi = nuovi

    # librerie e programmi dei moduli installati che hanno il codice
    disp = disponibili()
    reqs, bins = {}, {}
    for nome in installati:
        man = leggi_manifest(disp[nome]) if nome in disp else None
        ext = (man or {}).get("external_dependencies") or {}
        extra = os.path.join(disp[nome], REQ_PYPI) if nome in disp else ""
        pypi = open(extra).read().split() if extra and os.path.isfile(extra) else []
        for dep in list(ext.get("python", [])) + pypi:
            reqs.setdefault(dep, []).append(nome)
        for b in ext.get("bin", []):
            bins.setdefault(b, []).append(nome)

    def controlla():
        r = subprocess.run([py, "-c", CHECK], input=json.dumps(sorted(reqs)), capture_output=True, text=True)
        if r.returncode:
            sys.exit("controllo librerie fallito con %s: %s" % (py, r.stderr.strip()[-300:]))
        return json.loads(r.stdout)

    lib = controlla()
    print("Librerie Python richieste dai moduli: %d, mancanti: %d" % (len(reqs), len(lib)))
    for dep, perche in sorted(lib.items()):
        chi = ", ".join(sorted(reqs[dep])[:3])
        if a.solo_controllo:
            a_mano.append("libreria %s (%s, per %s): da installare con pip" % (dep, perche, chi))
            continue
        r = subprocess.run([py, "-m", "pip", "install", "-q", dep], capture_output=True, text=True)
        print("  pip install %s (per %s): %s" % (dep, chi, "ok" if r.returncode == 0 else "FALLITO"))
    if lib and not a.solo_controllo:
        for dep, perche in sorted(controlla().items()):
            a_mano.append("libreria %s ancora %s dopo pip (per %s)" % (dep, perche, ", ".join(sorted(reqs[dep])[:3])))
    for b, chi in sorted(bins.items()):
        if not shutil.which(b):
            a_mano.append("programma '%s' assente dal PATH (per %s): installalo a mano, es. brew install %s"
                          % (b, ", ".join(sorted(chi)[:3]), b))

    if a_mano:
        print("DA FARE A MANO (%d):" % len(a_mano))
        for x in a_mano:
            print("  - " + x)
        return 1
    print("Dipendenze a posto: si può procedere con copia e test.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
