from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import traceback
from pathlib import Path
from typing import NamedTuple

import mobase
from PyQt6.QtCore import QEventLoop, QFile, QLockFile, QProcess, QProcessEnvironment
from PyQt6.QtGui import QFontDatabase
from PyQt6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
                             QMessageBox, QPlainTextEdit, QProgressBar, QVBoxLayout, QWidget)

from . import modfiles

DEFAULT_REPO = "https://github.com/community-shaders/skyrim-community-shaders.git"
DEFAULT_BRANCH = "dev"
COMMIT_VAR = "<commit>"  # Replaced by the short hash in mod names.
DEFAULT_NAME = f"Community Shaders Dev {COMMIT_VAR}"
# Upstream's CMake preset for each build type. The preset's name is also its build folder.
PRESETS = {"release": "ALL", "dev": "Dev-Fast"}
# FidelityFX's shader compiler crashes on paths over Windows' limit of 260 characters, and its
# longest one takes 188 of them after the checkout's path.
MAX_SRC_PATH = 70
# Put in the .git folder of the plugin's own checkout. Updating discards local
# changes, so a checkout without it is never touched.
OWNED_FILE = "cs_dev_updater_owned"


class UpdateError(Exception):
    pass


class Cancelled(Exception):
    pass


class Request(NamedTuple):
    repo: str
    branch: str
    commit: str  # Empty for the latest on the branch.
    build: str  # A key of PRESETS.
    name: str  # May contain COMMIT_VAR.


class UpdateDialog(QDialog):
    def __init__(self, organizer: mobase.IOrganizer, work_dir: Path, parent: QWidget | None):
        super().__init__(parent)
        self._organizer = organizer
        self._work = work_dir
        self._src = work_dir / "src"
        self._process: QProcess | None = None
        self._running = False
        self._cancelled = False
        self._log_file = None

        self.setWindowTitle("Update Community Shaders Dev")
        self.resize(900, 560)
        self._commit = QLineEdit()
        self._commit.setPlaceholderText("Latest commit on the branch")
        self._commit.setToolTip("Short or full hash. It does not have to be on the branch below.")
        self._repo = QLineEdit(DEFAULT_REPO)
        self._repo.setToolTip("Git URL, GitHub owner/name, or the path of a local repository")
        self._branch = QLineEdit(DEFAULT_BRANCH)
        self._build_type = QComboBox()
        self._build_type.addItem("Release (optimized)", "release")
        self._build_type.addItem("Dev (not optimized, builds faster)", "dev")
        self._build_type.setToolTip("Dev is for testing changes: it uses upstream's Dev-Fast "
                                    "preset, and Community Shaders runs slower in the game.")
        self._mod_name = QLineEdit()
        self._mod_name.setPlaceholderText(DEFAULT_NAME)
        self._mod_name.setToolTip(f"{COMMIT_VAR} becomes the commit's short hash. An existing mod "
                                  "with the same name apart from the hash is updated and renamed.")
        self._status = QLabel()
        self._status.setWordWrap(True)
        self._progress = QProgressBar()
        self._progress.setTextVisible(False)
        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setMaximumBlockCount(5000)
        self._log.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self._update_button = buttons.addButton("Update", QDialogButtonBox.ButtonRole.AcceptRole)
        self._close_button = buttons.button(QDialogButtonBox.StandardButton.Close)
        buttons.accepted.connect(self._start)
        buttons.rejected.connect(self.reject)

        form = QFormLayout()
        form.addRow("Commit", self._commit)
        form.addRow("Repository", self._repo)
        form.addRow("Branch", self._branch)
        form.addRow("Build type", self._build_type)
        form.addRow("Mod name", self._mod_name)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        for widget in (self._status, self._progress, self._log, buttons):
            layout.addWidget(widget)
        self._update_button.setDefault(True)  # Only works once the button is in the dialog.
        self._commit.setFocus()
        self._mod_name.textChanged.connect(self._label_button)
        self._label_button()

    # -- window --------------------------------------------------------------

    def reject(self) -> None:
        if not self._running:
            super().reject()
            return
        answer = QMessageBox.question(self, self.windowTitle(), "Stop the update?")
        if answer == QMessageBox.StandardButton.Yes and self._running:
            self._cancelled = True
            self._kill()

    def _set_running(self, running: bool) -> None:
        self._running = running
        for widget in (self._commit, self._repo, self._branch, self._build_type,
                       self._mod_name, self._update_button):
            widget.setEnabled(not running)
        self._close_button.setText("Stop" if running else "Close")
        self._progress.setRange(0, 0 if running else 1)
        if not running:
            self._label_button()

    def _label_button(self) -> None:
        try:
            exists = bool(self._matching_mods(self._read_mod_name()))
        except (UpdateError, OSError):  # Such as a name that is still being typed.
            exists = False
        self._update_button.setText("Update" if exists else "Create")

    def _start(self) -> None:
        self._cancelled = False
        self._log.clear()
        self._set_running(True)
        try:
            request = self._read_form()
            self._work.mkdir(parents=True, exist_ok=True)
            lock = QLockFile(str(self._work / "update.lock"))
            lock.setStaleLockTime(0)
            if not lock.tryLock(0):
                raise UpdateError("Another Mod Organizer window is already running this update.")
            try:
                with open(self._work / "last_run.log", "w", encoding="utf-8") as self._log_file:
                    result = self._update(request)
            finally:
                self._log_file = None
                lock.unlock()
        except Cancelled:
            result = "Update stopped. The mod was not changed."
        except (UpdateError, OSError) as e:
            result = f"Update failed: {e}"
        except Exception as e:  # PyQt aborts MO2 on an exception that leaves a slot.
            self._append(traceback.format_exc())
            result = f"Update failed: {e!r}"
        self._set_running(False)
        self._status.setText(result)
        self._append(result)

    def _read_form(self) -> Request:
        commit = self._commit.text().strip().lower()
        if commit and not re.fullmatch("[0-9a-f]{4,40}", commit):
            raise UpdateError(f'"{commit}" is not a commit hash. Use 4 to 40 hex digits, or '
                              "leave it empty for the latest commit.")
        repo = self._repo.text().strip() or DEFAULT_REPO
        if re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            repo = f"https://github.com/{repo}.git"
        return Request(repo, self._branch.text().strip() or DEFAULT_BRANCH, commit,
                       self._build_type.currentData(), self._read_mod_name())

    def _read_mod_name(self) -> str:
        name = self._mod_name.text().strip() or DEFAULT_NAME
        name = re.sub(re.escape(COMMIT_VAR), COMMIT_VAR, name, flags=re.IGNORECASE)
        if re.search(r'[<>:"/\\|?*]|\.$', name.replace(COMMIT_VAR, "")):
            raise UpdateError('A mod name cannot contain < > : " / \\ | ? * or end with a dot. '
                              f"The only exception is {COMMIT_VAR}.")
        return name

    def _append(self, line: str) -> None:
        self._log.appendPlainText(line)
        if self._log_file:
            try:
                self._log_file.write(line + "\n")
                self._log_file.flush()
            except OSError:  # Disk full. PyQt would abort MO2 if this left a signal handler.
                self._log_file = None

    def _step(self, text: str) -> None:
        if self._cancelled:
            raise Cancelled
        self._status.setText(text)
        self._append(f"== {text}")
        self._status.repaint()

    # -- processes -----------------------------------------------------------

    def _run(self, program: str, args: list[str], cwd: Path,
             env: dict[str, str] | None = None) -> str:
        """Runs a program with its output in the log. Returns the output."""
        if self._cancelled:
            raise Cancelled
        process = QProcess()
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.setWorkingDirectory(str(cwd))
        environment = QProcessEnvironment.systemEnvironment()
        # Set for or by MO2's own Python, or would change what the build does.
        for name in ("PYTHONHOME", "PYTHONPATH", "SKIP_CONFIGURE"):
            environment.remove(name)
        environment.insert("GIT_TERMINAL_PROMPT", "0")
        for name, value in (env or {}).items():
            environment.insert(name, value)
        process.setProcessEnvironment(environment)

        output: list[str] = []
        pending = b""

        def read() -> None:
            nonlocal pending
            pending += process.readAll().data()
            # Git redraws its progress line with a lone \r. Keep those out of the log.
            *lines, pending = re.split(rb"(?<=\n)|(?<=\r)(?=[^\n])", pending)
            for raw in lines:
                if raw.endswith(b"\n"):
                    line = raw.decode("utf-8", "replace").rstrip()
                    output.append(line)
                    self._append(line)

        loop = QEventLoop()
        process.readyRead.connect(read)
        process.finished.connect(loop.quit)
        process.errorOccurred.connect(
            lambda error: loop.quit() if error == QProcess.ProcessError.FailedToStart else None)
        self._process = process
        process.start(program, args)
        if process.state() != QProcess.ProcessState.NotRunning:
            loop.exec()
        self._process = None
        read()
        if pending.strip():
            output.append(pending.decode("utf-8", "replace").rstrip())
            self._append(output[-1])

        if self._cancelled:
            raise Cancelled
        if process.error() == QProcess.ProcessError.FailedToStart:
            raise UpdateError(f"Could not start {program}: {process.errorString()}")
        if process.exitCode() != 0 or process.exitStatus() != QProcess.ExitStatus.NormalExit:
            raise UpdateError(f"{Path(program).name} exited with code {process.exitCode()}. "
                              f"The full log is in {self._work / 'last_run.log'}")
        return "\n".join(output)

    def _git(self, *args: str) -> str:
        return self._run("git", ["-c", "core.longpaths=true", *args], self._src)

    def _kill(self) -> None:
        # The compiler runs in grandchildren, which QProcess.kill() would leave behind.
        if self._process:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(self._process.processId())],
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)

    # -- update --------------------------------------------------------------

    def _update(self, request: Request) -> str:
        if len(str(self._src)) > MAX_SRC_PATH:
            raise UpdateError(f"The path {self._work} is too long for the build. Set work_dir in "
                              "this plugin's settings to a shorter one, such as C:\\csdev.")
        self._step(f"Checking {request.repo} for commits...")
        commit = self._fetch(request.repo, request.branch, request.commit)
        replaced = self._confirm_replaced_mod(request.name, commit, request.build)

        self._step(f"Getting the source of {commit}...")
        # The branch name and hash are shown in the game's Community Shaders menu.
        on_branch = ["--detach"] if request.commit else ["-B", request.branch]
        self._git("checkout", "--force", *on_branch, commit)
        self._git("submodule", "sync", "--recursive")
        self._git("submodule", "update", "--init", "--recursive", "--force", "--depth", "1",
                  "--progress")

        self._step(f"Making a {request.build} build of {commit}. The first one takes the "
                   "longest...")
        aio = self._build(PRESETS[request.build])

        self._step(f"Installing {commit}...")
        try:
            return self._install(aio, commit, replaced, request)
        except PermissionError as e:
            raise UpdateError(f"{e.filename} is in use or write-protected. Close the game and "
                              "any tool using the mod, then run the update again.") from e

    def _fetch(self, repo: str, branch: str, wanted: str) -> str:
        """Fetches the wanted commit, or the latest on the branch. Returns its short hash."""
        owned = self._src / ".git" / OWNED_FILE
        if not owned.exists():
            if self._src.exists() and any(self._src.iterdir()):
                raise UpdateError(f"{self._src} already exists and was not made by this plugin.")
            self._src.mkdir(exist_ok=True)
            self._git("init", "--quiet")
            owned.touch()

        # Left behind when an earlier run was stopped. Nothing else uses this checkout.
        for lock in (self._src / ".git").rglob("*.lock"):
            lock.unlink()

        # One remote per repository: file contents are fetched on demand, and git has to
        # be able to ask the repository that a commit came from.
        remote = "repo-" + hashlib.sha256(repo.encode()).hexdigest()[:12]
        self._git("config", f"remote.{remote}.url", repo)

        def fetch(*refs: str) -> None:
            # Full history without old file contents: small, and git describe still works.
            self._git("fetch", "--filter=blob:none", "--prune", "--progress", remote, *refs)

        def find(revision: str) -> str | None:
            try:
                return self._git("rev-parse", "--verify", "--quiet", "--short=9",
                                 revision + "^{commit}")
            except UpdateError:
                return None

        if not wanted:
            fetch(f"+refs/heads/{branch}:refs/remotes/{remote}/{branch}")
            return find(f"refs/remotes/{remote}/{branch}")
        if len(wanted) == 40:
            fetch(wanted)  # Also finds pull request commits, which are on no branch.
        else:
            # A short hash can only be looked up locally, so get every branch.
            fetch(f"+refs/heads/*:refs/remotes/{remote}/*")
        commit = find(wanted)
        if commit is None:
            raise UpdateError(f"Commit {wanted} was not found on any branch of {repo}, or the "
                              "hash is too short to be unique. Try the full hash.")
        return commit

    def _build(self, preset: str) -> Path:
        presets = self._src / "CMakePresets.json"
        if not presets.is_file() or f'"{preset}"' not in presets.read_text(encoding="utf-8"):
            raise UpdateError(f'This commit has no "{preset}" preset in CMakePresets.json, which '
                              "this build type needs.")
        build = self._src / "build" / preset
        aio = build / "aio"
        # The build only partly cleans this folder, so files deleted upstream could
        # stay in it. It is remade when missing. The release build only copies the DLL
        # there after linking, so that has to happen again.
        if aio.exists():
            shutil.rmtree(aio)
        (build / "Release" / "CommunityShaders.dll").unlink(missing_ok=True)

        # Started by its bare name, because cmd mishandles quoted paths with parentheses.
        self._run("cmd.exe", ["/d", "/c", r".\build.bat"], Path(__file__).parent,
                  env={"CSDEV_SRC": str(self._src),
                       "CSDEV_PRESET": preset,
                       "CSDEV_VCVARS": self._find_vcvars(),
                       # Otherwise idle MSBuild processes stay around after the build.
                       "MSBUILDDISABLENODEREUSE": "1"})
        if not (aio / "SKSE" / "Plugins" / "CommunityShaders.dll").is_file():
            raise UpdateError(f"The build finished, but {aio} has no CommunityShaders.dll.")
        return aio

    def _find_vcvars(self) -> str:
        vswhere = Path(os.environ["ProgramFiles(x86)"],
                       "Microsoft Visual Studio", "Installer", "vswhere.exe")
        if vswhere.is_file():
            found = subprocess.run(
                [str(vswhere), "-latest", "-products", "*", "-find",
                 r"VC\Auxiliary\Build\vcvars64.bat", "-utf8"],
                capture_output=True, text=True, encoding="utf-8",
                creationflags=subprocess.CREATE_NO_WINDOW).stdout.splitlines()
            if found:
                return found[0]
        raise UpdateError("The Visual Studio developer shell (vcvars64.bat) was not found.")

    # -- mod -----------------------------------------------------------------

    def _mod_named(self, name: str) -> mobase.IModInterface | None:
        mod_list = self._organizer.modList()
        for existing in mod_list.allMods():
            if existing.lower() == name.lower():
                return mod_list.getMod(existing)
        return None

    def _matching_mods(self, name: str) -> list[mobase.IModInterface]:
        """The mods that an update with this name could replace, normally one or none."""
        if COMMIT_VAR not in name:
            mod = self._mod_named(name)
            return [mod] if mod else []

        def marker(mod: mobase.IModInterface) -> dict | None:
            return modfiles.read_marker(Path(mod.absolutePath()))

        mod_list = self._organizer.modList()
        mods = [mod for mod in map(mod_list.getMod, mod_list.allMods()) if self._is_regular(mod)]
        if name == DEFAULT_NAME:  # Found by its marker, so also after the user renamed it.
            found = [mod for mod in mods if (marker(mod) or {}).get("default")]
            if found:
                return found
        pattern = "[0-9a-f]{7,40}".join(map(re.escape, name.split(COMMIT_VAR)))
        found = [mod for mod in mods if re.fullmatch(pattern, mod.name(), re.IGNORECASE)]
        if len(found) > 1:
            found = [mod for mod in found if marker(mod)] or found
        return found

    @staticmethod
    def _is_regular(mod: mobase.IModInterface) -> bool:
        return not (mod.isBackup() or mod.isForeign() or mod.isOverwrite() or mod.isSeparator())

    def _confirm_replaced_mod(self, name: str, commit: str, build: str) -> str | None:
        """Asks before an existing mod is replaced. Returns its name, None for a new mod."""
        new_name = name.replace(COMMIT_VAR, commit)
        same_name = self._mod_named(new_name)
        found = self._matching_mods(name)
        if len(found) > 1:
            names = ", ".join(f'"{mod.name()}"' for mod in found)
            raise UpdateError(f"More than one mod could be the one to update: {names}. Rename the "
                              f"ones to keep, and delete {modfiles.MARKER} from them.")
        mod = found[0] if found else None
        if mod is None:
            if (Path(self._organizer.modsPath()) / new_name).exists():
                raise UpdateError(f'There is a folder "{new_name}" in the mods folder that is not '
                                  "in the mod list. Refresh Mod Organizer or remove the folder.")
            return None
        if not self._is_regular(mod):
            raise UpdateError(f'"{mod.name()}" is not a regular mod and cannot be replaced.')
        if same_name and same_name.name() != mod.name():
            raise UpdateError(f'"{mod.name()}" cannot be renamed to "{new_name}", because another '
                              "mod has that name. Rename or remove that one first.")

        yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
        marker = modfiles.read_marker(Path(mod.absolutePath()))
        old_name = mod.name()  # MO2 may refresh, which destroys mod, while the question is open.
        default = no
        if marker is None:
            text = (f'Replace the mod "{old_name}" with a {build} build of {commit}?\n\nThis '
                    "plugin did not make that mod. All files in it will be moved to the Recycle "
                    "Bin.")
        elif (marker["commit"], marker["build"]) == (commit, build):
            text = (f'"{old_name}" is already a {build} build of {commit}. Build it again and '
                    "replace it?")
        else:
            text = f'Replace the mod "{old_name}" with a {build} build of {commit}?'
            default = yes
        if COMMIT_VAR in name and old_name != new_name:
            text += f'\n\nIt will be renamed to "{new_name}".'
        if QMessageBox.question(self, self.windowTitle(), text, yes | no, default) != yes:
            raise Cancelled
        return old_name

    def _install(self, aio: Path, commit: str, replaced: str | None, request: Request) -> str:
        name = request.name
        new_name = name.replace(COMMIT_VAR, commit)
        if replaced is None:
            mod = self._organizer.createMod(mobase.GuessedString(new_name))
            if mod is None:
                raise UpdateError(f'Mod Organizer could not create the mod "{new_name}".')
        else:
            mod = self._mod_named(replaced)
            if mod is None:
                raise UpdateError(f'The mod "{replaced}" no longer exists.')

        folder = Path(mod.absolutePath())
        marker = modfiles.read_marker(folder)
        if marker is None:
            self._recycle_contents(folder)
        # Naming the default mod explicitly updates it without making it a different mod.
        default = name == DEFAULT_NAME or bool(marker and marker["default"])
        modfiles.install(aio, folder, commit, request.build, default)

        rename = replaced is not None and COMMIT_VAR in name and replaced != new_name
        if rename:
            if not self._organizer.modList().renameMod(self._mod_named(replaced), new_name):
                raise UpdateError(f'{commit} was installed, but "{replaced}" could not be renamed '
                                  f'to "{new_name}". Close anything using the mod folder and '
                                  "rename it in the mod list.")
        # This destroys every mod object. Using mod after it crashes MO2.
        self._organizer.refresh()
        if replaced is None:
            return f'Created "{new_name}". Enable it in the mod list to use it.'
        if rename:
            return (f'Replaced "{replaced}" with a {request.build} build of {commit} and renamed '
                    f'it to "{new_name}".')
        return f'Replaced "{replaced}" with a {request.build} build of {commit}.'

    def _recycle_contents(self, folder: Path) -> None:
        """Empties a mod that this plugin did not make, except for MO2's own meta.ini."""
        modfiles.check_writable(folder.rglob("*"))
        for entry in folder.iterdir():
            if entry.name.lower() != "meta.ini" and not QFile(str(entry)).moveToTrash():
                raise UpdateError(f"{entry} could not be moved to the Recycle Bin.")
