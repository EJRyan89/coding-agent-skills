# .NET skills

The `dotnet` bundle installs two skills for C# solutions together:

- [`dotnet-format`](skills.md#dotnet-format) runs formatting, style, and analyzer checks, and the region layout
  checks, on the C# files changed on the current branch, and fixes them when asked.
- [`dotnet-dependencies`](skills.md#dotnet-dependencies) answers why a package or assembly is in a solution, which
  projects use an assembly, and which versions and binding redirects conflict, from a read-only graph of the
  solution's project files.

Each skill's section in the [skill reference](skills.md) describes its commands and output. This page describes what
the two share.

## Selecting the bundle

The bundle is opt-in: `python deploy.py --all` leaves it out. Add it with `--include dotnet`, or choose it from the
menu `python deploy.py` shows:

```bash
python deploy.py --all --include dotnet
```

Choosing either skill installs both, and once chosen the bundle stays installed on later `--all` runs.
[Deploying](installation.md#deploying) explains how an opt-in bundle stays chosen.

## Which projects the skills see

Both skills read a solution's project list through one reader, `dotnet_solution.py` in ejryan89-skill-core, so they list a
solution the same way and judge its entries by one rule:

- A solution is a `.sln`, whose `Project(...)` lines name the projects, or a `.slnx`, whose `Project` elements do,
  read whatever its encoding. A `.slnx` that declares a `DOCTYPE` or an entity is refused before it is parsed, and one
  that declares an XML namespace over 200 characters as the parser reaches it.
- A path a solution's entry or a project's `ProjectReference` names is made absolute from its text alone, without
  reaching the file system.
- An entry that lies outside the tree the skill works in, or that names a network share (`\\host\share` or `//host`)
  or a device (`\\?\` or `\\.\`), or that holds a segment Windows reserves as a device, such as `Con.cs`, on every
  platform, is refused and never opened or looked up, so a path a repository writes cannot make Windows contact another
  host as you. `dotnet-format` reports it as a `REFUSED` line; `dotnet-dependencies` as an `UNREADABLE` line naming the
  path and the reason.
- An entry that a symbolic link or junction on its way, its own name included, leads outside the tree is refused the
  same way, judged from each name's own metadata and each link's text, so nothing outside the tree is stat, listed,
  or opened to decide; a link whose target stays inside the tree is read through.
- Both skills read every path through one reader bound to their tree, `tree_reader.py` in ejryan89-skill-core,
  which judges each path by its text and its links that way before it stats, opens, lists, or searches it, and
  validation refuses a direct read in their scripts. `dotnet-dependencies` reads a package unpacked in the NuGet cache
  through a reader bound to the cache folder, so a package folder that a link leads out of the cache is reported, not
  followed. A path outside the tree is compared with another by its
  text, so no folder outside the tree is listed to compare it. Deciding whether a path lies in the tree still asks
  `path_keys` how the tree's own folders and the folders above them compare names, which lists each of those folders,
  the tree's parent included, and looks up one entry and its case-swapped name from their own metadata without
  following either, so a sibling of the tree may be looked up but is never followed, listed, or read.
- A solution, project, or settings file is read only when it is a regular file no larger than `READ_LIMIT_BYTES` in
  `dotnet_solution.py`; a larger file or a device is refused unread.
- A search of the repository for solutions or projects skips version-control, dependency, build-output, and Visual
  Studio folders, NuGet's `packages` folder, and nested checkouts, and does not follow a junction or symbolic link.

The tree differs by skill. `dotnet-format` works in the repository it formats, so the tree is the repository root
git names, and every file it formats lies under it. `dotnet-dependencies` examines the checkout holding the solution
or the directory searched, the nearest folder at or above it holding `.git`, else that directory, since a solution
in a subfolder routinely names projects in sibling folders of the same checkout. Its searches for
`Directory.Build.props`, `Directory.Build.targets`, `Directory.Packages.props`, and the `packages` folder start only
from a project it accepted, and a file one of them finds is read only inside that tree; the search for the `packages`
folder ends at the tree's top.

## Requirements

`dotnet-format` needs the .NET SDK, and the deprecated `dotnet-format` global tool only for an older solution. It runs
the SDK's `dotnet format` on a `.slnx` solution, which the global tool cannot open, and on a `.sln` whose projects are
all SDK-style, so a `.slnx` needs an SDK at the floor that reads it; it runs the global tool on any other `.sln`, one
holding a project in the format before SDK-style ones. `dotnet-dependencies` reads project
files and restores on its own, and uses the SDK for `dotnet nuget why` only through `ask_sdk.py`, which you approve, for a project
whose restore it cannot place. `python deploy.py check` reports both tools
and their floors, and [Requirements](installation.md#requirements) lists them with their install commands.
