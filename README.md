# odoo-strumenti

Plugin per [Claude Code](https://claude.com/claude-code) che rende più sicuro e affidabile lo sviluppo di moduli
**Odoo 18** (Community, Enterprise e OCA): test mirati con un esito di cui fidarsi, mai scritture per sbaglio su un
database di produzione, revisione delle modifiche e un hook che impedisce di "far passare" i test indebolendoli.

*English summary [below](#english).*

## Cosa contiene

| Componente | Cosa fa |
|---|---|
| Skill `odoo-test-su-db-vuoto` | Lancia i test di un modulo (intero, una classe o un metodo) su un database di prova `rev_*`/`test_*` con `run_odoo_tests.sh`. Prima di avviare Odoo fa controlli automatici sul codice (`controlla_modulo.py`): file o test non importati, modelli senza permessi, campi calcolati senza `@api.depends`, sintassi non più valida in Odoo 18 (`<tree>`, `attrs`, `name_get`…). L'esito è affidabile: 0 test eseguiti o modulo non caricato sono errori, non un verde. |
| Skill `odoo-verifica-su-copia` | Prima di scrivere su un database che non ha creato, Claude chiede se è produzione. Per la produzione lavora su una copia neutralizzata creata con `copy_db.sh` (backup datato, mail/cron/fetchmail spenti, `odoo-bin neutralize`). Su un Odoo nuovo, `prepara_dipendenze.py` trova i moduli installati nel database ma senza codice, li cerca in locale o li scarica da PyPI (OCA), e installa le librerie Python mancanti. |
| Agente `odoo-test-reviewer` | Su richiesta rivede un diff: lancia un solo giro dei test che riguardano le modifiche, controlla la specifica se gliela dai e riporta al massimo 5 rilievi, ognuno con una prova. Non modifica file. |
| Hook `guard_tests.py` | Prima di ogni modifica a un file di test blocca skip, asserzioni banali ed eccezioni ingoiate, e chiede conferma per asserzioni tolte o cambiate e valori attesi modificati. Per un via libera di 10 minuti: `touch ~/.claude/hooks/allow_test_edit`. |

Skill, agente e messaggi sono in italiano; Claude risponde comunque nella lingua in cui gli scrivi.

## Installazione

In Claude Code:

```
/plugin marketplace add INEabo06/odoo-strumenti
/plugin install odoo-strumenti@odoo-strumenti
```

Per provarlo da una cartella locale: `claude --plugin-dir /percorso/odoo-strumenti`.

## Requisiti

- Un'istanza Odoo 18 locale. Gli script cercano la **radice** risalendo dalla cartella corrente: è la cartella che
  contiene `odoo-bin` (clone standard di Odoo) oppure `odoo/odoo-bin` (Odoo in una sotto-cartella, moduli tuoi in
  `addons/`). In alternativa imposta `ODOO_ROOT`.
- Python dell'istanza in `<radice>/.venv/bin/python`, oppure `ODOO_PYTHON`.
- PostgreSQL con `psql`, `createdb`, `dropdb`, `pg_dump`, `pg_restore` nel `PATH`.
- Python 3.9 o successivo per l'hook.

Gli script lavorano solo sul computer dove gira Claude Code.

## Esempi

```bash
# test di una classe su rev_mio_modulo (creato se non esiste, poi riusato con -u)
skills/odoo-test-su-db-vuoto/scripts/run_odoo_tests.sh mio_modulo TestCalcolo

# tutta la suite, da zero, con i moduli OCA presi dall'addons_path del file di configurazione
skills/odoo-test-su-db-vuoto/scripts/run_odoo_tests.sh --fresh --conf odoo.conf mio_modulo

# copia neutralizzata di un database di produzione, con gli allegati
skills/odoo-verifica-su-copia/scripts/copy_db.sh --filestore cliente_prod test_cliente

# cosa manca per far partire un database arrivato da fuori (solo controllo, non installa nulla)
python3 skills/odoo-verifica-su-copia/scripts/prepara_dipendenze.py -d cliente_prod -c odoo.conf --solo-controllo
```

Di solito non serve lanciarli a mano: Claude usa le skill da solo quando chiedi di lanciare test o di lavorare su un
database.

## Sicurezza

- `run_odoo_tests.sh` rifiuta qualsiasi database che non cominci per `rev_` o `test_`.
- `copy_db.sh` non scrive mai sull'origine e rifiuta se la copia esiste già.
- `prepara_dipendenze.py` legge il database senza scriverlo. Modifica il file `.conf` solo dopo averne fatto una copia
  `.bak`, e non scarica mai moduli Enterprise né quelli che escludi con `--escludi`.

## Sviluppo

```bash
python3 -m unittest hooks/test_guard_tests.py
```

## Licenza

MIT, vedi [LICENSE](LICENSE).

---

## English

**odoo-strumenti** is a Claude Code plugin for developing **Odoo 18** modules safely:

- **`odoo-test-su-db-vuoto`** (skill): runs a module's tests (whole module, a class or a single method) on a throwaway
  `rev_*`/`test_*` database. Before starting Odoo it runs static checks on the module: code or tests not imported, models
  without access rights, stored computed fields without `@api.depends`, syntax removed in Odoo 18. Zero tests run or a
  module that fails to load is reported as an error, never as a pass.
- **`odoo-verifica-su-copia`** (skill): before writing to a database it did not create, Claude asks whether it is
  production. If it is, Claude works on a neutralized copy (dated backup, outgoing mail/crons/fetchmail disabled,
  `odoo-bin neutralize`). It can also fetch modules that are installed in a database but missing from the addons path,
  locally or from PyPI (OCA), and install missing Python libraries.
- **`odoo-test-reviewer`** (agent): reviews a diff, runs only the related tests once, and reports at most five findings,
  each with evidence. It never edits files.
- **`guard_tests.py`** (hook): blocks edits that weaken tests (skips, trivial assertions, swallowed exceptions) and asks
  before assertions or expected values are removed or changed.

Install with `/plugin marketplace add INEabo06/odoo-strumenti`, then
`/plugin install odoo-strumenti@odoo-strumenti`. Requirements: a local Odoo 18 checkout, PostgreSQL client tools and
Python 3.9 or later. The skills and messages are written in Italian; Claude still answers in your language.

License: MIT.
