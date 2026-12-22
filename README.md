# Community Shaders Dev Updater

A Mod Organizer 2 plugin that builds the `dev` branch of
[Community Shaders](https://github.com/community-shaders/skyrim-community-shaders) and installs it
as a mod named `Community Shaders Dev <commit>`.

It builds locally because the project's CI only publishes builds of pull requests and releases, not
of `dev`.

## Requirements

- Mod Organizer 2.5 with a Skyrim Special Edition or Skyrim VR instance
- Git on `PATH`
- What Community Shaders needs to build: Visual Studio 2026 with the C++ workload, CMake and vcpkg
  components, and Python 3.10 or newer

## Install

Download `cs_dev_updater-<version>.zip` from the
[releases page](https://github.com/hakasapl/MO2PluginCSDevUpdater/releases), extract the
`cs_dev_updater` folder into Mod Organizer's `plugins` folder, and restart Mod Organizer.

## Use

Choose **Tools > Tool Plugins > Update Community Shaders Dev**, then press **Update**, or **Create** when
no existing mod matches the mod name.

| Field | Meaning |
| --- | --- |
| Commit | Short or full hash to build. Empty builds the latest commit on the branch. |
| Repository | Git URL, GitHub `owner/name`, or the path of a local repository, for building a fork. |
| Branch | Branch to take the latest commit from. Not used when a commit is given. |
| Build type | **Release** is the optimized build that upstream ships. **Dev** is not optimized: it builds faster, but Community Shaders runs slower in the game. |
| Mod name | Name of the mod to create or replace. `<commit>` in it becomes the short hash. Empty uses `Community Shaders Dev <commit>`. |

A commit from a pull request that is on no branch of the repository needs its full hash.

If the mod already exists, you are asked before it is replaced. Its position in the load order, and
whether it is enabled, stay the same. A new mod starts disabled, like any newly installed mod.

- **Mod name with `<commit>`, or empty:** a mod whose name matches apart from the hash is replaced and
  renamed to the new hash. With `My CS <commit> test`, `My CS a14bbff72 test` becomes
  `My CS f2e72da84 test`. The default mod is found even if you renamed it.
- **Mod name without `<commit>`:** the mod with exactly that name is replaced and keeps its name.

If the mod to replace was not made by this plugin, its files are moved to the Recycle Bin first.

## What a repository needs

A fork that keeps upstream's build files works as it is. Otherwise, the commit that is built must have
the following.

For both build types:

- `BuildRelease.bat` in the root. It has to run without input, and end with a non-zero exit code when
  the build fails.
- `CMakePresets.json` in the root, with the preset for the build type (see below).
- An AIO folder, `build/<preset>/aio`, as the result. It is copied into the mod as it is, so it has to
  look like a mod folder, and it must contain `SKSE/Plugins/CommunityShaders.dll`.
- Submodules, if any, that Git can fetch without asking for a password in the terminal.

| Build type | Preset | What the plugin runs |
| --- | --- | --- |
| Release | `ALL` | `BuildRelease.bat` without arguments. It has to build the preset and fill `build/ALL/aio`. |
| Dev | `Dev-Fast` | `BuildRelease.bat Dev-Fast`, which has to build the DLL, and then `cmake --install build/Dev-Fast --prefix <checkout>/build/Dev-Fast/aio`. The `install()` rules in `CMakeLists.txt` have to add the DLL and all other mod files. |

Upstream has the `Dev-Fast` preset since commit `7fc1ec359` (June 2026), so older commits, and forks
that have not merged it, only support release builds.

`BuildDevFast.bat` and the other `Build*.bat` files are not used.

## How it works

- The source is kept in `plugins/data/cs_dev_updater/src`, separate from any checkout of your own. It
  takes several GB. To move it, set `work_dir` in the plugin's settings.
- The path of the `cs_dev_updater` data folder, or of `work_dir`, can have at most 66 characters. The
  build would exceed Windows' path length limit otherwise.
- The first build takes much longer when the installed MSVC toolset is older than the one used for
  CommonLibSSE's prebuilt library, because CMake then compiles that library too. Updating Visual
  Studio avoids it.
- The build runs in the Visual Studio developer shell, and the resulting AIO folder is copied into the
  mod.
- Each build type has its own build folder, so the first build of each takes the longest.
- Mods made by the plugin contain the file `cs_dev_updater.json`. To keep an old build, copy the mod
  under another name and delete that file from the copy.
- When one of these mods is updated, only files that came from a build are replaced or removed. Files
  you added to the mod stay.
- The log of the last run is `plugins/data/cs_dev_updater/last_run.log`.
