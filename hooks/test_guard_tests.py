"""Test dell'hook guard_tests.py: lo si lancia come fa Claude Code, con il JSON su stdin."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard_tests.py")
TEST_PATH = "/proj/addons/mod/tests/test_calcolo.py"

OLD = """    def test_ore(self):
        res = calcola(8)
        self.assertEqual(res, 480)
        self.assertTrue(res > 0)
"""


def run_hook(payload, env=None):
    full_env = dict(os.environ, GUARD_TESTS_ALLOW_FILE="/nonexistent/allow_test_edit")
    full_env.update(env or {})
    proc = subprocess.run([sys.executable, HOOK], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=20, env=full_env)
    assert proc.returncode == 0, proc.stderr
    if not proc.stdout.strip():
        return None
    out = json.loads(proc.stdout)["hookSpecificOutput"]
    assert out["hookEventName"] == "PreToolUse"
    return out["permissionDecision"], out["permissionDecisionReason"]


def edit(path, old, new):
    return {"tool_name": "Edit", "tool_input": {"file_path": path, "old_string": old, "new_string": new}}


class TestGuardTests(unittest.TestCase):

    # --- cosa deve passare senza domande -------------------------------------------------------
    def test_file_non_di_test_ignorato(self):
        self.assertIsNone(run_hook(edit("/proj/addons/mod/models/calc.py", "x = 1", "x = 2")))

    def test_aggiungere_asserzioni_ok(self):
        new = OLD + "        self.assertEqual(calcola(0), 0)\n"
        self.assertIsNone(run_hook(edit(TEST_PATH, OLD, new)))

    def test_modifica_senza_asserzioni_ok(self):
        self.assertIsNone(run_hook(edit(TEST_PATH, "        res = calcola(8)\n", "        res = calcola(8)  # otto ore\n")))

    def test_aggiungere_un_test_nuovo_ok(self):
        new = OLD + "\n    def test_zero(self):\n        self.assertEqual(calcola(0), 0)\n"
        self.assertIsNone(run_hook(edit(TEST_PATH, OLD, new)))

    # --- cosa chiede conferma all'utente -------------------------------------------------------
    def test_valore_atteso_cambiato_chiede(self):
        new = OLD.replace("480", "450")
        decision, reason = run_hook(edit(TEST_PATH, OLD, new))
        self.assertEqual(decision, "ask")
        self.assertIn("480", reason)
        self.assertIn("450", reason)

    def test_asserzione_rimossa_chiede(self):
        new = OLD.replace("        self.assertTrue(res > 0)\n", "")
        self.assertEqual(run_hook(edit(TEST_PATH, OLD, new))[0], "ask")

    def test_asserzione_commentata_chiede(self):
        new = OLD.replace("        self.assertTrue(res > 0)", "        # self.assertTrue(res > 0)")
        self.assertEqual(run_hook(edit(TEST_PATH, OLD, new))[0], "ask")

    def test_tolleranza_allargata_chiede(self):
        old = "        self.assertAlmostEqual(x, 1.0, places=4)\n"
        new = "        self.assertAlmostEqual(x, 1.0, places=1)\n"
        self.assertEqual(run_hook(edit(TEST_PATH, old, new))[0], "ask")

    def test_test_eliminato_chiede(self):
        old = OLD + "\n    def test_altro(self):\n        self.assertEqual(1, 1)\n"
        self.assertEqual(run_hook(edit(TEST_PATH, old, OLD))[0], "ask")

    def test_import_tolto_da_tests_init_chiede(self):
        old = "from . import test_a\nfrom . import test_b\n"
        new = "from . import test_a\n"
        self.assertEqual(run_hook(edit("/proj/addons/mod/tests/__init__.py", old, new))[0], "ask")

    def test_multiedit_con_valore_cambiato_chiede(self):
        payload = {"tool_name": "MultiEdit", "tool_input": {"file_path": TEST_PATH, "edits": [
            {"old_string": "x = 1", "new_string": "x = 2"},
            {"old_string": OLD, "new_string": OLD.replace("480", "450")},
        ]}}
        self.assertEqual(run_hook(payload)[0], "ask")

    def test_write_che_sovrascrive_file_esistente_chiede(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "tests", "test_x.py")
            os.makedirs(os.path.dirname(path))
            with open(path, "w") as fh:
                fh.write(OLD)
            payload = {"tool_name": "Write", "tool_input": {"file_path": path, "content": OLD.replace("480", "450")}}
            self.assertEqual(run_hook(payload)[0], "ask")

    def test_write_di_file_nuovo_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "tests", "test_nuovo.py")
            payload = {"tool_name": "Write", "tool_input": {"file_path": path, "content": OLD}}
            self.assertIsNone(run_hook(payload))

    # --- cosa blocca ---------------------------------------------------------------------------
    def test_skip_aggiunto_nega(self):
        new = "    @unittest.skip('rotto')\n" + OLD
        self.assertEqual(run_hook(edit(TEST_PATH, OLD, new))[0], "deny")

    def test_skiptest_aggiunto_nega(self):
        new = OLD.replace("        res = calcola(8)\n", "        self.skipTest('da rivedere')\n        res = calcola(8)\n")
        self.assertEqual(run_hook(edit(TEST_PATH, OLD, new))[0], "deny")

    def test_pytest_xfail_nega(self):
        new = "@pytest.mark.xfail\n" + "def test_a():\n    assert f() == 1\n"
        old = "def test_a():\n    assert f() == 1\n"
        self.assertEqual(run_hook(edit("/proj/tests/test_a.py", old, new))[0], "deny")

    def test_js_test_skip_nega(self):
        old = "it('calcola', () => { expect(f()).toBe(1); });"
        new = "it.skip('calcola', () => { expect(f()).toBe(1); });"
        self.assertEqual(run_hook(edit("/proj/src/calc.test.js", old, new))[0], "deny")

    def test_asserzione_banale_nega(self):
        new = OLD.replace("        self.assertEqual(res, 480)\n", "        self.assertTrue(True)\n")
        self.assertEqual(run_hook(edit(TEST_PATH, OLD, new))[0], "deny")

    def test_eccezione_ingoiata_nega(self):
        new = OLD.replace("        res = calcola(8)\n",
                          "        try:\n            res = calcola(8)\n        except Exception:\n            pass\n")
        self.assertEqual(run_hook(edit(TEST_PATH, OLD, new))[0], "deny")

    # --- Bash ----------------------------------------------------------------------------------
    def test_bash_sed_su_test_chiede(self):
        cmd = "sed -i '' 's/480/450/' addons/mod/tests/test_calcolo.py"
        self.assertEqual(run_hook({"tool_name": "Bash", "tool_input": {"command": cmd}})[0], "ask")

    def test_bash_rm_di_test_chiede(self):
        cmd = "rm addons/mod/tests/test_calcolo.py"
        self.assertEqual(run_hook({"tool_name": "Bash", "tool_input": {"command": cmd}})[0], "ask")

    def test_bash_normale_ok(self):
        for cmd in ("ls -la", "git status", ".venv/bin/python odoo/odoo-bin -d x --test-enable --test-tags /mod",
                    "grep -rn assertEqual addons/mod/tests"):
            self.assertIsNone(run_hook({"tool_name": "Bash", "tool_input": {"command": cmd}}), cmd)

    def test_bash_crea_test_di_un_modulo_nuovo_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            cmd = ("mkdir -p x_mod/tests && echo 'from . import test_x' > x_mod/tests/__init__.py"
                   " && printf 'x' > %s/x_mod/tests/test_x.py" % tmp)
            self.assertIsNone(run_hook({"tool_name": "Bash", "cwd": tmp, "tool_input": {"command": cmd}}))

    def test_bash_sovrascrive_test_esistente_chiede(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "mod", "tests"))
            with open(os.path.join(tmp, "mod", "tests", "__init__.py"), "w") as fh:
                fh.write("from . import test_calcolo\n")
            cmd = "echo '' > mod/tests/__init__.py"
            self.assertEqual(run_hook({"tool_name": "Bash", "cwd": tmp, "tool_input": {"command": cmd}})[0], "ask")

    def test_bash_sed_su_altro_file_e_test_solo_eseguiti_ok(self):
        cmd = "sed -i '' 's/a/b/' skills/x/SKILL.md\npython3 hooks/test_remind_review.py | tail -3"
        self.assertIsNone(run_hook({"tool_name": "Bash", "tool_input": {"command": cmd}}))

    # --- modalità senza nessuno a cui chiedere, via libera dell'utente --------------------------
    def _changed(self, mode):
        payload = edit(TEST_PATH, OLD, OLD.replace("480", "450"))
        payload["permission_mode"] = mode
        return payload

    def test_in_modalita_default_resta_ask(self):
        self.assertEqual(run_hook(self._changed("default"))[0], "ask")

    def test_in_modalita_auto_il_chiedi_diventa_blocco(self):
        for mode in ("auto", "bypassPermissions", "dontAsk"):
            decision, reason = run_hook(self._changed(mode))
            self.assertEqual(decision, "deny", mode)
            self.assertIn("allow_test_edit", reason)

    def test_via_libera_recente_lascia_passare_il_chiedi(self):
        with tempfile.TemporaryDirectory() as tmp:
            allow = os.path.join(tmp, "allow_test_edit")
            open(allow, "w").close()
            self.assertIsNone(run_hook(self._changed("auto"), {"GUARD_TESTS_ALLOW_FILE": allow}))

    def test_via_libera_scaduto_non_vale(self):
        with tempfile.TemporaryDirectory() as tmp:
            allow = os.path.join(tmp, "allow_test_edit")
            open(allow, "w").close()
            os.utime(allow, (1, 1))
            self.assertEqual(run_hook(self._changed("auto"), {"GUARD_TESTS_ALLOW_FILE": allow})[0], "deny")

    def test_via_libera_non_sblocca_gli_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            allow = os.path.join(tmp, "allow_test_edit")
            open(allow, "w").close()
            payload = edit(TEST_PATH, OLD, "    @unittest.skip('x')\n" + OLD)
            self.assertEqual(run_hook(payload, {"GUARD_TESTS_ALLOW_FILE": allow})[0], "deny")

    # --- valori cambiati fuori dalle asserzioni (variabile "expected", dati di input) ----------------
    def test_valore_atteso_in_variabile_chiede(self):
        old = "        expected = 480\n        self.assertEqual(res, expected)\n"
        new = "        expected = 450\n        self.assertEqual(res, expected)\n"
        decision, reason = run_hook(edit(TEST_PATH, old, new))
        self.assertEqual(decision, "ask")
        self.assertIn("480", reason)
        self.assertIn("450", reason)

    def test_dato_di_input_cambiato_chiede(self):
        old = "        day = date(2026, 11, 26)\n"
        new = "        day = date(2026, 11, 27)\n"
        self.assertEqual(run_hook(edit(TEST_PATH, old, new))[0], "ask")

    def test_stringa_cambiata_chiede(self):
        old = "        mode = 'hours'\n"
        new = "        mode = 'bands'\n"
        self.assertEqual(run_hook(edit(TEST_PATH, old, new))[0], "ask")

    def test_rinomina_senza_valori_ok(self):
        old = "        expected = 480\n"
        new = "        atteso = 480\n"
        self.assertIsNone(run_hook(edit(TEST_PATH, old, new)))

    def test_righe_nuove_con_valori_ok(self):
        old = "        a = 1\n"
        new = "        a = 1\n        b = 2\n"
        self.assertIsNone(run_hook(edit(TEST_PATH, old, new)))

    def test_valore_in_variabile_auto_nega(self):
        old = "        expected = 480\n"
        payload = edit(TEST_PATH, old, "        expected = 450\n")
        payload["permission_mode"] = "auto"
        self.assertEqual(run_hook(payload)[0], "deny")

    def test_valore_cambiato_in_file_non_di_test_ok(self):
        self.assertIsNone(run_hook(edit("/proj/addons/mod/models/calc.py", "x = 480\n", "x = 450\n")))

    def test_valore_cambiato_in_commento_ok(self):
        self.assertIsNone(run_hook(edit(TEST_PATH, "        # valori 480\n", "        # valori 450\n")))

    # --- robustezza ----------------------------------------------------------------------------
    def test_input_non_valido_non_rompe(self):
        proc = subprocess.run([sys.executable, HOOK], input="non json", capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
