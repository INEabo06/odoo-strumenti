#!/usr/bin/env bash
# Copia un database Odoo in uno di prova, in sicurezza: backup datato, restore, mail in uscita e cron spenti.
#
# Uso: copy_db.sh [--filestore] <origine> <copia>
#   Non tocca l'origine (solo pg_dump). Rifiuta se la copia esiste già.
#   --filestore  copia anche data/filestore/<origine> (serve se si verificano allegati/immagini)
# Radice dell'istanza: cartella con odoo-bin o odoo/odoo-bin (cercata dalla cartella corrente, o ODOO_ROOT).
# Dopo il restore: SQL proprio (mail, cron, fetchmail, coda mail) + `odoo-bin neutralize` ufficiale (i data/neutralize.sql
# di tutti i moduli installati: pagamenti, webhook, ecc.). ODOO_CONF = file di configurazione per l'addons-path (facoltativo).
set -euo pipefail

filestore=0
if [[ "${1:-}" == "--filestore" ]]; then filestore=1; shift; fi
[[ $# -eq 2 ]] || { awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0" >&2; exit 64; }
src="$1"; dst="$2"
[[ "$src" != "$dst" ]] || { echo "origine e copia coincidono" >&2; exit 64; }

root="${ODOO_ROOT:-}"
if [[ -z "$root" ]]; then
  d="$PWD"
  while [[ "$d" != "/" ]]; do
    if [[ -f "$d/odoo/odoo-bin" || -f "$d/odoo-bin" ]]; then root="$d"; break; fi
    d="$(dirname "$d")"
  done
fi
[[ -n "$root" ]] || { echo "radice Odoo non trovata: imposta ODOO_ROOT" >&2; exit 64; }
# sorgente di Odoo: <radice>/odoo (Odoo in una sotto-cartella) oppure la radice stessa (clone standard di Odoo)
if [[ -f "$root/odoo/odoo-bin" ]]; then odoodir="$root/odoo"; elif [[ -f "$root/odoo-bin" ]]; then odoodir="$root"; else
  echo "odoo-bin non trovato in $root né in $root/odoo" >&2; exit 64; fi

dbs="$(psql -lqt | cut -d'|' -f1 | tr -d ' ')"
grep -qx -- "$src" <<<"$dbs" || { echo "database origine '$src' inesistente" >&2; exit 64; }
if grep -qx -- "$dst" <<<"$dbs"; then echo "la copia '$dst' esiste già: sceglila diversa o fai dropdb tu" >&2; exit 64; fi

mkdir -p "$root/backups"
dump="$root/backups/${src}_prima_copia_$(date +%Y-%m-%d_%H%M).dump"
echo "backup di '$src' -> $dump"
pg_dump -Fc "$src" -f "$dump"
createdb "$dst"
pg_restore --no-owner -d "$dst" "$dump"

# la copia di dati reali non deve scrivere al mondo esterno
psql -q -d "$dst" <<'SQL'
DO $$
BEGIN
  IF to_regclass('ir_mail_server') IS NOT NULL THEN UPDATE ir_mail_server SET active = false; END IF;
  IF to_regclass('ir_cron') IS NOT NULL THEN UPDATE ir_cron SET active = false; END IF;
  IF to_regclass('fetchmail_server') IS NOT NULL THEN UPDATE fetchmail_server SET active = false; END IF;
  IF to_regclass('mail_mail') IS NOT NULL THEN UPDATE mail_mail SET state = 'cancel' WHERE state = 'outgoing'; END IF;
END $$;
SQL

py="${ODOO_PYTHON:-$root/.venv/bin/python}"
[[ -x "$py" ]] || py="$(command -v python3)"
if [[ -n "${ODOO_CONF:-}" ]]; then cfg=(-c "$ODOO_CONF"); else
  ap="$odoodir/addons"
  [[ -d "$root/addons" && "$root/addons" != "$odoodir/addons" ]] && ap="$ap,$root/addons"
  cfg=(--addons-path="$ap")
fi
if (cd "$root" && "$py" "$odoodir/odoo-bin" neutralize "${cfg[@]}" -d "$dst" --log-level=warn); then
  neutr="neutralize ufficiale applicato"
else
  neutr="ATTENZIONE: odoo-bin neutralize fallito (restano mail, cron e fetchmail spenti dal SQL)"
  echo "$neutr" >&2
fi

if [[ $filestore -eq 1 && -d "$root/data/filestore/$src" ]]; then
  cp -R "$root/data/filestore/$src" "$root/data/filestore/$dst"
  echo "filestore copiato"
fi

echo "FATTO. Origine '$src' intatta; copia '$dst' con mail in uscita, cron e fetchmail spenti, coda mail annullata; $neutr."
echo "Backup: $dump"
echo "Server: odoo-bin ... -d $dst --max-cron-threads=0 (password admin sulla copia: dalla shell Odoo, mai sull'origine)"
echo "Pulizia: dropdb $dst"
