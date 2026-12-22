"""Community Shaders Dev Updater for Mod Organizer 2.

Tool Plugins > Update Community Shaders Dev: builds the latest dev branch of
Community Shaders and installs it as the mod "Community Shaders Dev <commit>".
"""
from __future__ import annotations

from pathlib import Path

import mobase
from PyQt6.QtGui import QIcon

from .dialog import UpdateDialog

PLUGIN_NAME = "Community Shaders Dev Updater"


class CSDevUpdaterTool(mobase.IPluginTool):
    def __init__(self):
        super().__init__()
        self._organizer: mobase.IOrganizer | None = None

    def init(self, organizer: mobase.IOrganizer) -> bool:
        self._organizer = organizer
        return True

    def name(self) -> str:
        return PLUGIN_NAME

    def author(self) -> str:
        return "hakasapl"

    def description(self) -> str:
        return "Builds the latest Community Shaders dev branch and installs it as a mod."

    def version(self) -> mobase.VersionInfo:
        return mobase.VersionInfo(1, 0, 0, mobase.ReleaseType.FINAL)

    def requirements(self) -> list[mobase.IPluginRequirement]:
        return [mobase.PluginRequirementFactory.gameDependency(
            ["Skyrim Special Edition", "Skyrim VR"])]

    def settings(self) -> list[mobase.PluginSetting]:
        return [mobase.PluginSetting(
            "work_dir",
            "Folder for the source checkout and build files, several GB "
            "(empty: plugins/data/cs_dev_updater). Keep the path short.",
            "")]

    def displayName(self) -> str:
        return "Update Community Shaders Dev"

    def tooltip(self) -> str:
        return "Build the latest Community Shaders dev branch and update its mod"

    def icon(self) -> QIcon:
        return QIcon()

    def display(self) -> None:
        work_dir = self._organizer.pluginSetting(PLUGIN_NAME, "work_dir")
        if not work_dir:
            work_dir = Path(self._organizer.pluginDataPath()) / "cs_dev_updater"
        UpdateDialog(self._organizer, Path(work_dir), self._parentWidget()).exec()


def createPlugin() -> mobase.IPlugin:
    return CSDevUpdaterTool()
