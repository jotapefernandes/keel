"""`subprocess.run` falso: nada de Keychain, notificação ou launchctl reais."""
import shlex
import subprocess


class FakeRun:
    def __init__(self):
        self.calls = []      # (argv, stdin)
        self.keychain = {}
        self.notifications = []
        self.notify_ok = True

    def __call__(self, argv, **kwargs):
        stdin = kwargs.get("input")
        self.calls.append((list(argv), stdin))
        program = argv[0].rsplit("/", 1)[-1]
        code, out = 0, ""
        if program == "security":
            code, out = self._security(argv[1:], stdin)
        elif program == "osascript":
            if self.notify_ok:
                self.notifications.append((argv[-2], argv[-1]))
            else:
                code = 1
        elif program not in ("launchctl", "open"):
            raise AssertionError("comando inesperado: %r" % (argv,))
        return subprocess.CompletedProcess(argv, code, out, "")

    def _security(self, args, stdin):
        if args == ["-i"]:
            args = shlex.split(stdin)
        options = dict(zip(args[1:], args[2:]))
        account = args[args.index("-a") + 1]
        if args[0] == "add-generic-password":
            self.keychain[account] = args[args.index("-w") + 1]
            return 0, ""
        if account not in self.keychain:
            return 44, ""
        if args[0] == "delete-generic-password":
            del self.keychain[account]
            return 0, ""
        return 0, self.keychain[account] + "\n"
