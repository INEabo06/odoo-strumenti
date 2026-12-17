---
name: odoo-verifica-su-copia
description: Su un Odoo nuovo per un database, prima di tutto procurare moduli e librerie mancanti con prepara_dipendenze.py. Prima di scrivere su un database Odoo che non hai creato tu (-u/-i, script con commit, dati di prova): classificarlo con l'utente (produzione, backup lavorabile, usa e getta) e, se è produzione, lavorare su una copia neutralizzata creata con copy_db.sh. Non serve per database rev_*/test_* creati per i test.
---

# Lavorare su un database Odoo

## Passo 0: classificare il database (sempre)

Il nome non dice se è produzione: **non dedurlo, chiedilo** (domanda a scelta chiusa), dopo aver guardato la memoria del
progetto. Produzione → sola lettura o copia; backup neutralizzato → ci si lavora, con un dump prima di scritture grosse;
usa e getta → libero. Non estendere la risposta a database con nomi simili. Senza risposta: produzione. Salvala in memoria.

## Passo 1: dipendenze mancanti (Odoo nuovo o database arrivato da fuori)

```bash
cd <radice> && python3 ${CLAUDE_SKILL_DIR}/scripts/prepara_dipendenze.py -d <db> -c <conf> [--solo-controllo] [--escludi PREFISSO]
```

Legge dal database i moduli installati (non lo scrive) e, per quelli senza codice nell'addons-path: li cerca nelle cartelle
locali della radice, poi li scarica da PyPI (moduli OCA, in `<radice>/addons/pypi-oca`), e aggiorna l'addons-path del conf
(copia `.bak` prima). Poi installa con pip, nel Python dell'istanza, le librerie richieste dai moduli. Non procura mai i
moduli enterprise né quelli esclusi con `--escludi` (per esempio il prefisso dei tuoi moduli privati): li elenca in `DA FARE A MANO`, insieme ai programmi (`bin`)
mancanti. Uscita 0 = tutto a posto. Va rilanciato finché resta solo ciò che è da fare a mano, poi si passa al resto.

## Copia di un database di produzione

```bash
${CLAUDE_SKILL_DIR}/scripts/copy_db.sh [--filestore] <origine> <copia>
```

Backup datato in `<radice>/backups/`, restore, mail/cron/fetchmail spenti, coda mail annullata, poi `odoo-bin neutralize`
(i `data/neutralize.sql` di tutti i moduli installati; con moduli fuori da `<radice>/addons` passa `ODOO_CONF=<file .conf>`).
Rifiuta se la copia esiste, non tocca l'origine, stampa come ripulire. Radice (cartella con `odoo-bin` o `odoo/odoo-bin`)
trovata risalendo o `ODOO_ROOT`.
**Se lo script non c'è: fermati e segnalalo; mai `find /` o `find ~`.**

Sulla copia: `-u <modulo>` con `--max-cron-threads=0` e una porta libera; password admin solo sulla copia (shell Odoo);
dati di prova con un prefisso fisso e uno script che li cancella per prefisso; nel browser apri `/odoo/<modello>/<id>`, non
un id di azione (cambia tra database); controlla quello che vedi anche con una `SELECT`.

## Leggere o provare un calcolo senza scrivere

```bash
cd <radice> && .venv/bin/python <odoo-bin> shell -c <conf> -d <db> --no-http < script.py 2>&1 | grep -v INFO
```

Nello script: ogni prova dentro `with env.cr.savepoint():` e alla fine `env.cr.rollback()`; mai `commit()`, niente
mail/cron/webhook. Così si possono riprodurre i numeri di un caso reale anche su un database da non modificare.

Alla fine: ferma solo i processi che hai avviato e di' su quale database hai lavorato, dov'è il backup, cosa resta e come ripulire.
