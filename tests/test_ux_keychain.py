import unittest

from moodlesync import keychain
from tests.test_ux_fakes import FakeRun

URL = "https://moodle.example.test"
TOKEN = "0123456789abcdef0123456789abcdef"


class KeychainTest(unittest.TestCase):
    def test_token_never_in_argv(self):
        run = FakeRun()
        keychain.set_token(URL, TOKEN, run=run)
        self.assertEqual(keychain.get_token(URL, run=run), TOKEN)
        keychain.delete_token(URL, run=run)
        self.assertIsNone(keychain.get_token(URL, run=run))
        for argv, _ in run.calls:
            self.assertNotIn(TOKEN, " ".join(argv))

    def test_rejects_injection_into_security_stdin(self):
        run = FakeRun()
        for bad in ('a"\ndelete-keychain', "a b", "a\\b", "a'b"):
            with self.assertRaises(keychain.KeychainError):
                keychain.set_token(URL, bad, run=run)
        self.assertEqual(run.calls, [])

    def test_silent_failure_is_detected(self):
        run = FakeRun()
        run._security = lambda args, stdin: (0, "") if args == ["-i"] else (44, "")
        with self.assertRaises(keychain.KeychainError):
            keychain.set_token(URL, TOKEN, run=run)


if __name__ == "__main__":
    unittest.main()
