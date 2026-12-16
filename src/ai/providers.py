"""The AI command line tools a redesign can be asked of: find, install, sign in, and one question.

Each runs under the user's own account, in a fresh temporary folder, about one image. Text visible
in the footage reaches the model, so none of them is given tools it can act with.
"""

import base64
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from src.arm.armrig import Cancelled
from src.core.errors import AppError, issue

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
TIMEOUT = 300


def failure(code, message, fix, detail=""):
    return AppError(issue(code, message, "AI 수정", fix, "", detail=detail[-1500:]))


def clean_env():
    """A server started from inside a Claude Code session must not hand that session down."""
    return {k: v for k, v in os.environ.items() if not (k.startswith("CLAUDE") and k != "CLAUDE_CONFIG_DIR")}


def run(command, timeout=30):
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        timeout=timeout,
        creationflags=HIDDEN,
        env=clean_env(),
        check=False,
    )


def stop(process):
    if os.name == "nt":  # an npm shim is cmd.exe: the whole tree has to go
        run(["taskkill", "/T", "/F", "/PID", str(process.pid)])
    process.kill()
    process.wait()


class Provider:
    name = ""  # shown to the user
    company = ""  # where the images go
    command = ""  # executable name
    override = ""  # environment variable naming the executable
    places = ()  # (environment variable, path) of installs not yet on a running server's PATH
    package = None  # npm package, or None when it is installed by hand
    install_command = ""
    install_url = ""
    login_args = ()
    console_login = False  # the sign-in needs a window the user can type in
    login_process = None

    def find(self):
        named = os.environ.get(self.override)
        if named:
            return named if Path(named).is_file() else None
        found = shutil.which(self.command)
        if found:
            return found
        for base, name in self.places:
            root = os.environ.get(base)
            if root and (Path(root) / name).is_file():
                return str(Path(root) / name)
        return None

    def signed_in(self, exe):
        raise NotImplementedError

    def status(self):
        exe = self.find()
        out = {
            "name": self.name,
            "company": self.company,
            "installed": False,
            "logged_in": False,
            "version": "",
            "can_install": self.package is not None and shutil.which("npm") is not None,
            "npm": self.package is not None,
            "command": self.install_command,
            "url": self.install_url,
        }
        if exe:
            try:
                version = run([exe, "--version"])
                if version.returncode == 0:
                    out.update(installed=True, version=version.stdout.strip())
                    out["logged_in"] = self.signed_in(exe)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
        return out

    def install(self):
        if not self.package:
            raise failure("AI_INSTALL_BY_HAND", f"{self.name}는 직접 설치해야 합니다.", self.install_url)
        npm = shutil.which("npm")
        if not npm:
            raise failure("AI_NPM_MISSING", "npm을 찾을 수 없습니다.", "Node.js를 설치한 뒤 서버를 다시 시작하세요.")
        by_hand = f"터미널에서 {self.install_command} 를 실행해 보세요."
        try:
            done = run([npm, "install", "-g", self.package], timeout=600)
        except subprocess.TimeoutExpired:
            raise failure("AI_INSTALL_FAILED", "설치가 10분 안에 끝나지 않았습니다.", by_hand) from None
        if done.returncode != 0:
            raise failure("AI_INSTALL_FAILED", f"{self.name} 설치에 실패했습니다.", by_hand, done.stderr or done.stdout)
        return self.status()

    def login(self):
        """Start the sign-in and return at once; the page polls status()."""
        exe = self.find()
        if not exe:
            raise failure("AI_NOT_INSTALLED", f"{self.name}가 설치되어 있지 않습니다.", "먼저 설치하세요.")
        if self.login_process and self.login_process.poll() is None:
            stop(self.login_process)
        quiet = {} if self.console_login else dict.fromkeys(("stdin", "stdout", "stderr"), subprocess.DEVNULL)
        self.login_process = subprocess.Popen(
            [exe, *self.login_args],
            creationflags=NEW_CONSOLE if self.console_login else HIDDEN,
            env=clean_env(),
            **quiet,
        )

    # --- one question ---
    def invocation(self, exe, folder, prompt, schema):
        """(command, bytes for stdin). folder holds sheet.png."""
        raise NotImplementedError

    def answer(self, folder, log):
        """The parsed JSON answer; raises on anything else."""
        raise NotImplementedError

    def ask(self, prompt, image, schema, cancelled=lambda: False):
        exe = self.find()
        if not exe:
            raise failure("AI_NOT_INSTALLED", f"{self.name}가 설치되어 있지 않습니다.", "AI 수정 버튼에서 설치하세요.")
        with tempfile.TemporaryDirectory(prefix="handmotion-ai-", ignore_cleanup_errors=True) as tmp:
            folder = Path(tmp)
            shutil.copyfile(image, folder / "sheet.png")
            command, sent = self.invocation(exe, folder, prompt, schema)
            (folder / "stdin").write_bytes(sent)
            with (folder / "stdin").open("rb") as stdin, (folder / "out.txt").open("wb") as out, (folder / "log.txt").open("wb") as log:
                process = subprocess.Popen(
                    command, cwd=folder, stdin=stdin, stdout=out, stderr=log, creationflags=HIDDEN, env=clean_env()
                )
                began = time.monotonic()
                while process.poll() is None:
                    if cancelled():
                        stop(process)
                        raise Cancelled
                    if time.monotonic() - began > TIMEOUT:
                        stop(process)
                        raise failure("AI_TIMEOUT", "AI 응답이 5분 안에 오지 않았습니다.", "잠시 후 다시 시도하세요.")
                    time.sleep(0.2)
            said = (folder / "out.txt").read_text(encoding="utf-8", errors="replace")
            try:
                if process.returncode != 0:
                    raise ValueError(f"exit {process.returncode}")
                answer = self.answer(folder, said)
                if not isinstance(answer, dict):
                    raise ValueError("no structured answer")
                return answer
            except (OSError, ValueError, KeyError) as e:
                detail = f"{e}\n{said[-700:]}\n" + (folder / "log.txt").read_text(encoding="utf-8", errors="replace")[-700:]
                raise failure(
                    "AI_FAILED", f"{self.name}가 결과를 돌려주지 않았습니다.", "로그인과 사용 한도를 확인한 뒤 다시 시도하세요.", detail
                ) from None


class Codex(Provider):
    name, company, command, override = "Codex CLI", "OpenAI", "codex", "HANDMOTION_CODEX"
    places = (("APPDATA", "npm/codex.cmd"), ("LOCALAPPDATA", "Programs/OpenAI/Codex/bin/codex.exe"))
    package = "@openai/codex"
    install_command = f"npm install -g {package}"
    login_args = ("login",)

    def signed_in(self, exe):
        return run([exe, "login", "status"]).returncode == 0

    def invocation(self, exe, folder, prompt, schema):
        (folder / "schema.json").write_text(json.dumps(schema), encoding="utf-8")
        command = [
            exe, "exec", "-i", "sheet.png",
            "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--ignore-rules",
            "-s", "read-only", "--disable", "shell_tool", "--disable", "unified_exec",
            "--output-schema", "schema.json", "-o", "answer.json", "-",
        ]  # fmt: skip
        return command, prompt.encode()

    def answer(self, folder, said):
        return json.loads((folder / "answer.json").read_text(encoding="utf-8"))


class Claude(Provider):
    name, company, command, override = "Claude Code", "Anthropic", "claude", "HANDMOTION_CLAUDE"
    places = (("USERPROFILE", ".local/bin/claude.exe"), ("APPDATA", "npm/claude.cmd"))
    package = "@anthropic-ai/claude-code"
    install_command = f"npm install -g {package}"
    login_args = ("auth", "login")
    console_login = True

    def signed_in(self, exe):
        return bool(json.loads(run([exe, "auth", "status"]).stdout).get("loggedIn"))

    def invocation(self, exe, folder, prompt, schema):
        # The image goes in the message itself, so no tool is needed at all.
        picture = base64.b64encode((folder / "sheet.png").read_bytes()).decode()
        content = [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": picture}},
            {"type": "text", "text": prompt},
        ]
        message = {"type": "user", "message": {"role": "user", "content": content}}
        command = [
            exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--tools", "", "--safe-mode", "--strict-mcp-config", "--no-session-persistence",
            "--json-schema", json.dumps(schema),
        ]  # fmt: skip
        return command, (json.dumps(message) + "\n").encode()

    def answer(self, folder, said):
        for line in reversed(said.splitlines()):
            if line.startswith("{") and json.loads(line).get("type") == "result":
                return json.loads(line)["structured_output"]
        raise ValueError("no result line")


class Gemini(Provider):
    """Through Antigravity CLI: Google moved personal accounts off Gemini CLI to it."""

    name, company, command, override = "Antigravity CLI (Gemini)", "Google", "agy", "HANDMOTION_AGY"
    places = (("LOCALAPPDATA", "agy/bin/agy.exe"),)
    install_command = ""
    install_url = "https://antigravity.google"
    console_login = True  # running it without arguments asks to sign in

    def signed_in(self, exe):
        done = run([exe, "models"])
        return done.returncode == 0 and "gemini" in done.stdout.lower()

    def invocation(self, exe, folder, prompt, schema):
        command = [
            exe, "--sandbox", "--disable-slash-commands", "--output-format", "json",
            "--json-schema", json.dumps(schema), "--print-timeout", f"{TIMEOUT}s",
            "-p", "@sheet.png " + prompt,
        ]  # fmt: skip
        return command, b""

    def answer(self, folder, said):
        return json.loads(said)["structured_output"]


PROVIDERS = {"codex": Codex(), "claude": Claude(), "gemini": Gemini()}
