---
name: odoo-test-su-db-vuoto
description: Eseguire o scrivere test Odoo 18 di qualsiasi modulo (suite, una classe o un test) su un database di prova rev_/test_ con lo script run_odoo_tests.sh, che fa i controlli automatici sul codice e dà l'esito vero (0 test o modulo non caricato = errore). Usalo ogni volta che si lanciano o si scrivono test Odoo, e quando i test falliscono senza capire se è colpa del codice o dei dati.
---

# Test Odoo su database di prova

```bash
${CLAUDE_SKILL_DIR}/scripts/run_odoo_tests.sh [--fresh] [--src DIR] [--db NOME] [--conf FILE] [--max-failed N] <modulo[,modulo2]> [Classe | Classe.test_metodo ...]
```

Usa lo script (percorso assoluto), non ricostruire il comando a mano. Radice Odoo (cartella con `odoo-bin` o `odoo/odoo-bin`) trovata
risalendo dalla cartella corrente, o `ODOO_ROOT=<radice>` nello stesso comando. Modulo fuori da `<radice>/addons` e dal
repository corrente (modulo nuovo, commit estratto con `git archive <sha> | tar -x -C <dir>`): `--src <cartella che lo
contiene>`. Database con moduli enterprise/OCA in altre cartelle: `--conf <file .conf>` (ne prende solo l'`addons_path`).
Dati veri: copia con `copy_db.sh` (skill `odoo-verifica-su-copia`) e `--db <copia>`. Solo database `rev_*`/`test_*`.
**Se non trovi lo script: fermati e segnalalo; mai `find /` o `find ~`** (richieste di accesso macOS).

## Cosa stampa e come leggerlo

- **`CONTROLLI SUL CODICE`** (prima di avviare Odoo, <1 s; da solo: `python3 ${CLAUDE_SKILL_DIR}/scripts/controlla_modulo.py <cartella modulo>`):
  codice o test non importati, modelli senza permessi, calcolati memorizzati senza `@api.depends`, file del manifest
  mancanti o non elencati, `<tree>`/`attrs`/`states`, `name_get`, `track_visibility`, `@api.multi`, `group_operator`,
  `check_access_rights`. Gli `ERRORE` vanno corretti. Un errore nuovo riconoscibile dal testo che si ripresenta diventa
  un controllo in questo script, non una regola scritta qui.
- **Uscita 0**: `0 failed, 0 error(s) of N tests` con N > 0 (Odoo non stampa "Ran N tests").
- **Uscita 1**: test falliti, elencati. Gli `ERROR` nel log fuori dall'elenco sono spesso attesi (mock di un guasto).
- **Uscita 2**: non è un verde: 0 test (tag sbagliato, test non importato) o modulo non caricato; se l'installazione
  fallisce lo script stampa la causa.
- **`AVVISI DEL MODULO`**: avvisi di Odoo al caricamento sui modelli del modulo (permessi mancanti, etichette doppie): da
  correggere prima di dire che è finito.

## Suite veloce

- Durante il lavoro: solo la classe o il metodo toccati (`-u`, secondi). L'intera suite una volta, a fine lavoro, con `--fresh`.
- Suite che si rompe in blocco: `--max-failed N`.
- Un test fallisce: rilancialo da solo con `--fresh`; se passa era un residuo di dati. **Non si indebolisce un test per
  farlo passare.** Riporta sempre i numeri veri.

## Scrivere test: pochi e inerenti

Un test per regola o comportamento richiesto; i casi limite (zero, soglia esatta, data di confine, decimali, utente senza
il gruppo) come `subTest` dentro quel test, non come test separati. Prima di aggiungere, cerca se un test esistente copre
già il caso ed estendilo. Niente test di getter, etichette o viste banali. Valori attesi ricalcolati a mano, mai copiati
dall'output del codice. Permessi con `with_user`, non `sudo()`.

Trappole provate in Odoo 18: `assertRaises((A, B))` con una tupla dà `TypeError` (usa `UserError`, da cui derivano
`ValidationError` e `AccessError`); mai `self.env.cr.commit()` in un test; nella shell Odoo gli helper dei test si
importano da `odoo.addons.<modulo>.tests...`.
