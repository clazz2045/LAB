import importlib.util
import io
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.dont_write_bytecode = True

_hme_path = Path(__file__).resolve().parent.parent / "integrations" / "shortcuts" / "hide_my_email.py"
_spec = importlib.util.spec_from_file_location("hide_my_email", _hme_path)
assert _spec is not None and _spec.loader is not None
hide_my_email = importlib.util.module_from_spec(_spec)
sys.modules["hide_my_email"] = hide_my_email
_spec.loader.exec_module(hide_my_email)


class FakeStdin(io.StringIO):
    def __init__(self, text="", is_tty=False):
        super().__init__(text)
        self._is_tty = is_tty

    def isatty(self):
        return self._is_tty


class BrokenPipeStdout:
    def write(self, _text):
        raise BrokenPipeError("Broken pipe")

    def flush(self):
        pass


class TestHideMyEmail(unittest.TestCase):
    def test_resolve_label_priority(self):
        self.assertEqual(
            hide_my_email.resolve_label(
                ["hide_my_email.py", "  Allegro  "],
                FakeStdin("Ignorowane", is_tty=False),
            ),
            "Allegro",
        )
        self.assertEqual(
            hide_my_email.resolve_label(
                ["hide_my_email.py", "   "],
                FakeStdin("  Z Stdin \n", is_tty=False),
            ),
            "Z Stdin",
        )
        self.assertEqual(
            hide_my_email.resolve_label(
                ["hide_my_email.py"],
                FakeStdin("   \n", is_tty=False),
            ),
            "Skróty",
        )
        self.assertEqual(
            hide_my_email.resolve_label(
                ["hide_my_email.py"],
                FakeStdin("", is_tty=True),
            ),
            "Skróty",
        )

    @patch("hide_my_email.shutil.which", return_value="/usr/local/bin/icloud-hme")
    @patch("hide_my_email.subprocess.run")
    def test_success_utf8_label_and_subprocess_kwargs(self, mock_run, _mock_which):
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=(
                "◆ iCloud HME\n"
                "  ● Using z.jasiolek@gmail.com\n"
                "  Generating 1 email(s) • PERMANENT\n"
                "  ✓ crisp.otter_01@icloud.com\n"
            ),
            stderr="",
        )
        email, err = hide_my_email.generate_via_icloud_hme("Żółć-Gęślą-Jaźń")
        self.assertEqual(email, "crisp.otter_01@icloud.com")
        self.assertIsNone(err)
        self.assertEqual(mock_run.call_args[0][0][-2:], ["--label", "Żółć-Gęślą-Jaźń"])
        kwargs = mock_run.call_args[1]
        self.assertEqual(kwargs["encoding"], "utf-8")
        self.assertEqual(kwargs["errors"], "replace")
        self.assertEqual(kwargs["timeout"], 30)

    @patch("hide_my_email.shutil.which", return_value="/custom/bin/icloud-hme")
    @patch("hide_my_email.subprocess.run")
    def test_expired_session_uses_dynamic_hme_path_and_hides_gmail(self, mock_run, _mock_which):
        mock_run.return_value = MagicMock(
            returncode=1,
            stdout=(
                "◆ iCloud HME\n"
                "  ● Using z.jasiolek@gmail.com\n"
                "  ✗ Session expired, please re-authenticate\n"
            ),
            stderr="",
        )
        email, err = hide_my_email.generate_via_icloud_hme("Skróty")
        self.assertIsNone(email)
        self.assertIn("/custom/bin/icloud-hme auth", err)
        self.assertNotIn("z.jasiolek@gmail.com", err)

    @patch("hide_my_email.shutil.which", return_value="/usr/local/bin/icloud-hme")
    @patch("hide_my_email.subprocess.run")
    def test_nonzero_exit_filters_using_account_line(self, mock_run, _mock_which):
        mock_run.return_value = MagicMock(
            returncode=1,
            stdout="  ● Using jan.kowalski@icloud.com\n  ✗ Unexpected error\n",
            stderr="",
        )
        email, err = hide_my_email.generate_via_icloud_hme("Test")
        self.assertIsNone(email)
        self.assertTrue(err.startswith("Błąd:"))
        self.assertIn("Unexpected error", err)
        self.assertNotIn("jan.kowalski@icloud.com", err)
        self.assertNotIn("Using", err)

    @patch("hide_my_email.shutil.which", return_value="/usr/local/bin/icloud-hme")
    @patch(
        "hide_my_email.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd=["icloud-hme"], timeout=30),
    )
    def test_timeout_expired_returns_clean_error_and_exits_1(self, _mock_run, _mock_which):
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with patch.object(sys, "argv", ["hide_my_email.py", "Płatności"]), \
             patch.object(sys, "stdout", stdout_buf), \
             patch.object(sys, "stderr", stderr_buf):
            with self.assertRaises(SystemExit) as ctx:
                hide_my_email.main()

        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("BŁĄD: Przekroczono limit czasu oczekiwania", stdout_buf.getvalue())
        self.assertIn("30s", stderr_buf.getvalue())

    @patch("hide_my_email.shutil.which", return_value="/usr/local/bin/icloud-hme")
    @patch("hide_my_email.subprocess.run")
    def test_zero_exit_without_hme_ignores_using_icloud(self, mock_run, _mock_which):
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout="  ● Using jan.kowalski@icloud.com\n",
            stderr="",
        )
        email, err = hide_my_email.generate_via_icloud_hme("Test")
        self.assertIsNone(email)
        self.assertEqual(err, "Nie znaleziono adresu email w odpowiedzi serwera.")

    @patch("hide_my_email.shutil.which", return_value="/usr/local/bin/icloud-hme")
    @patch("hide_my_email.subprocess.run")
    def test_main_uses_stdin_utf8_label_and_exits_1_on_error(self, mock_run, _mock_which):
        mock_run.return_value = MagicMock(
            returncode=1,
            stdout="  ● Using z.jasiolek@gmail.com\n  ✗ Session expired, please re-authenticate\n",
            stderr="",
        )
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with patch.object(sys, "argv", ["hide_my_email.py", ""]), \
             patch.object(sys, "stdin", FakeStdin("Płatności żółć\n", is_tty=False)), \
             patch.object(sys, "stdout", stdout_buf), \
             patch.object(sys, "stderr", stderr_buf):
            with self.assertRaises(SystemExit) as ctx:
                hide_my_email.main()

        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("BŁĄD: Sesja iCloud wygasła", stdout_buf.getvalue())
        self.assertNotIn("z.jasiolek@gmail.com", stdout_buf.getvalue())
        self.assertEqual(mock_run.call_args[0][0][-2:], ["--label", "Płatności żółć"])

    @patch("hide_my_email.shutil.which", return_value="/usr/local/bin/icloud-hme")
    @patch("hide_my_email.subprocess.run")
    def test_broken_pipe_on_stdout_is_handled_gracefully(self, mock_run, _mock_which):
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout="  ✓ crisp.otter_01@icloud.com\n",
            stderr="",
        )
        with patch.object(sys, "argv", ["hide_my_email.py", "Sklep"]), \
             patch.object(sys, "stdout", BrokenPipeStdout()):
            with self.assertRaises(SystemExit) as ctx:
                hide_my_email.main()
        self.assertEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
