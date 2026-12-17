#!/usr/bin/env bash
# Lancia i test di uno o più moduli Odoo su un database di prova rev_<modulo> (mai su database con dati veri).
#
# Uso: run_odoo_tests.sh [--fresh] [--src DIR] [--db NOME] [--port N] [--max-failed N] [--conf FILE] <modulo[,modulo2]> [tag ...]
#   tag: nome di classe o Classe.test_metodo (diventa /<modulo>:<tag>), oppure un tag Odoo completo (/mod:Classe, :Classe.m).
#        Senza tag gira l'INTERO modulo (viene segnalato).
#   --fresh    ricrea il database da zero (-i); senza, se esiste lo riusa con -u (più veloce)
#   --src DIR  cartella con i moduli da testare al posto di quelli in addons/ (es. un commit estratto con git archive)
#   --db NOME  database di prova; deve cominciare per rev_ o test_ (rifiuta gli altri)
#   --max-failed N  Odoo salta i test rimanenti dopo N fallimenti/errori (ODOO_TEST_MAX_FAILED_TESTS)
#   --conf FILE  prende l'addons_path da un file .conf (moduli enterprise/OCA in altre cartelle; anche ODOO_CONF).
#              Del file si usa solo addons_path: log, porta e database restano quelli dello script.
# Radice dell'istanza: la cartella con odoo-bin o odoo/odoo-bin (cercata risalendo dalla cartella corrente, o ODOO_ROOT).
# Python: ODOO_PYTHON, altrimenti <radice>/.venv/bin/python, altrimenti python3. Moduli cercati in <radice>/addons e nel repository corrente.
# Esito: 0 verde, 1 test falliti, 2 nessun riepilogo (crash, 0 test). Il log completo è in ${TMPDIR:-/tmp}/<db>.log
set -euo pipefail

fresh=0; src=""; db=""; port=""; maxfailed=""; conf="${ODOO_CONF:-}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --fresh) fresh=1; shift ;;
    --src) src="$2"; shift 2 ;;
    --db) db="$2"; shift 2 ;;
    --port) port="$2"; shift 2 ;;
    --max-failed) maxfailed="$2"; shift 2 ;;
    --conf) conf="$2"; shift 2 ;;
    -h|--help) awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"; exit 0 ;;
    *) break ;;
  esac
done
[[ $# -ge 1 ]] || { echo "manca il modulo (vedi --help)" >&2; exit 64; }
modules="$1"; shift
first="${modules%%,*}"
db="${db:-rev_${first}}"
[[ "$db" =~ ^(rev|test)_ ]] || { echo "rifiuto il database '$db': deve cominciare per rev_ o test_" >&2; exit 64; }

root="${ODOO_ROOT:-}"
if [[ -z "$root" ]]; then
  d="$PWD"
  while [[ "$d" != "/" ]]; do
    if [[ -f "$d/odoo/odoo-bin" || -f "$d/odoo-bin" ]]; then root="$d"; break; fi
    d="$(dirname "$d")"
  done
fi
[[ -n "$root" ]] || { echo "radice Odoo non trovata (serve odoo-bin o odoo/odoo-bin): lancia dalla cartella del repository o imposta ODOO_ROOT" >&2; exit 64; }
# sorgente di Odoo: <radice>/odoo (Odoo in una sotto-cartella) oppure la radice stessa (clone standard di Odoo)
if [[ -f "$root/odoo/odoo-bin" ]]; then odoodir="$root/odoo"; elif [[ -f "$root/odoo-bin" ]]; then odoodir="$root"; else
  echo "odoo-bin non trovato in $root né in $root/odoo" >&2; exit 64; fi

tags=""
if [[ $# -eq 0 ]]; then
  tags="/${first}"
  echo "ATTENZIONE: nessun tag, gira l'intero modulo ${first}" >&2
else
  for t in "$@"; do
    case "$t" in
      /*|:*) piece="$t" ;;
      *) piece="/${first}:${t}" ;;
    esac
    tags="${tags:+$tags,}$piece"
  done
fi

if [[ -z "$port" ]]; then
  port="$(python3 - <<'EOF'
import socket
for p in range(8110, 8200):
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", p)) != 0:
            print(p); break
EOF
)"
fi

py="${ODOO_PYTHON:-$root/.venv/bin/python}"
[[ -x "$py" ]] || py="$(command -v python3)"
addons="$odoodir/addons"
[[ -d "$root/addons" && "$root/addons" != "$odoodir/addons" ]] && addons="$addons,$root/addons"
if [[ -n "$conf" ]]; then
  [[ -f "$conf" ]] || { echo "file conf non trovato: $conf" >&2; exit 64; }
  addons="$(python3 - "$conf" <<'EOF2'
import configparser, sys
c = configparser.ConfigParser(); c.read(sys.argv[1])
print(",".join(p.strip() for p in c.get("options", "addons_path", fallback="").replace("\n", "").split(",") if p.strip()))
EOF2
)"
  [[ -n "$addons" ]] || { echo "nessun addons_path in $conf" >&2; exit 64; }
fi
repo="$(git rev-parse --show-toplevel 2>/dev/null || true)"
[[ "$repo" == "$HOME" || "$repo" == "/" ]] && repo=""   # mai scansionare la home o la radice del disco
# i moduli possono stare in sotto-cartelle (addons/<repo>/<modulo>): aggiungo la cartella che contiene ciascun modulo
IFS=',' read -ra wanted <<<"$modules"
moddirs=()
for m in "${wanted[@]}"; do
  [[ -n "$src" && -f "$src/$m/__manifest__.py" ]] && { moddirs+=("$src/$m"); continue; }
  manifest=""
  for base in "$root/addons" "$repo"; do
    [[ -n "$base" && -d "$base" ]] || continue
    manifest="$(find "$base" -maxdepth 4 -type f -path "*/${m}/__manifest__.py" 2>/dev/null | head -1)"
    [[ -n "$manifest" ]] && break
  done
  [[ -n "$manifest" ]] || continue
  moddirs+=("$(dirname "$manifest")")
  parent="$(dirname "$(dirname "$manifest")")"
  [[ ",$addons," == *",$parent,"* ]] || addons="$parent,$addons"
done
[[ -n "$src" ]] && addons="$src,$addons"

exists=0
psql -lqt | cut -d'|' -f1 | grep -qw -- "$db" && exists=1
if [[ $fresh -eq 1 && $exists -eq 1 ]]; then dropdb "$db"; exists=0; fi
if [[ $exists -eq 0 ]]; then flag="-i"; createdb "$db"; else flag="-u"; fi

# controlli automatici sul codice (senza database, <1 s): errori di Odoo 18 riconoscibili dal testo
if [[ ${#moddirs[@]} -gt 0 ]]; then
  checks="$(python3 "$(dirname "$0")/controlla_modulo.py" "${moddirs[@]}" 2>&1 || true)"
  if [[ -n "$checks" ]]; then
    echo "CONTROLLI SUL CODICE (da correggere, ERRORE prima di tutto):" >&2
    echo "$checks" | head -30 | sed 's/^/  /' >&2
  fi
fi

logdir="${TMPDIR:-/tmp}"
log="${logdir%/}/${db}.log"
echo "radice=$root db=$db ($flag $modules) porta=$port tag=$tags"
start=$(date +%s)
set +e
(cd "$root" && ${maxfailed:+env ODOO_TEST_MAX_FAILED_TESTS=$maxfailed} "$py" "$odoodir/odoo-bin" --addons-path="$addons" -d "$db" "$flag" "$modules" \
  --test-enable --test-tags "$tags" --stop-after-init --without-demo=all --http-port="$port" \
  --max-cron-threads=0 > "$log" 2>&1)
status=$?
set -e
secs=$(( $(date +%s) - start ))

summary="$(grep 'odoo.tests.result:' "$log" | tail -1 || true)"
echo "tempo=${secs}s log=$log"
if [[ -z "$summary" ]]; then
  echo "NESSUN RIEPILOGO dei test (odoo uscito con $status). Errori nel log:" >&2
  errs="$(grep -E ' (ERROR|CRITICAL) |^[A-Za-z_.]*(Error|Exception): ' -A3 "$log" | grep -vE '^\s+(File |\^|~)' | head -25)"
  if [[ -n "$errs" ]]; then echo "$errs" | cut -c1-240 >&2; else tail -20 "$log" >&2; fi
  exit 2
fi
echo "${summary#*odoo.tests.result: }"
# avvisi di caricamento che riguardano i moduli testati (prima che partano i test): vanno corretti
if [[ ${#moddirs[@]} -gt 0 ]]; then
  names="$( (printf '%s\n' "${wanted[@]}"; grep -rhoE "^\s*_(name|inherit)\s*=\s*['\"][a-z0-9_.]+['\"]" "${moddirs[@]}" --include=*.py 2>/dev/null \
    | sed -E "s/.*['\"]([a-z0-9_.]+)['\"]/\1/") | sort -u | sed 's/\./\\./g' | paste -sd'|' -)"
  warn="$(awk '/: Starting [A-Za-z_]+\.test/ {exit} {print}' "$log" | grep -E ' (WARNING|ERROR) ' \
    | grep -E "(^|[^a-z0-9_.])(${names})([^a-z0-9_]|$)" | grep -v ' odoo.tests' | sed -E 's/^[0-9-]+ [0-9:,]+ [0-9]+ //' | sort -u | head -15 || true)"
  if [[ -n "$warn" ]]; then
    echo "AVVISI DEL MODULO al caricamento (da correggere):" >&2
    echo "$warn" | cut -c1-240 | sed 's/^/  /' >&2
  fi
fi
if grep -qE 'not installable, skipped|inconsistent states' "$log"; then
  echo "MODULO NON CARICATO (dipendenze mancanti o modulo fuori dall'addons-path):" >&2
  grep -E 'not installable, skipped|inconsistent states' "$log" | head -5 | cut -c1-200 >&2
  exit 2
fi
if grep -qE ' of 0 tests ' <<<"$summary"; then
  echo "0 TEST ESEGUITI: tag o modulo sbagliati, o test senza @tagged('post_install', '-at_install')" >&2
  exit 2
fi
if grep -q 'Remaining tests will be skipped' "$log"; then
  echo "INTERROTTO da --max-failed $maxfailed: i test rimanenti NON sono stati eseguiti (il totale sopra li esclude)" >&2
fi
grep -E ': (FAIL|ERROR): ' "$log" | sed -E 's/^.*: (FAIL|ERROR): /  \1 /' | sort -u | head -40 || true
if grep -qE ' 0 failed, 0 error\(s\) of' <<<"$summary"; then exit 0; fi
exit 1
