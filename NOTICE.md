# Where this comes from

This is a changed copy of JARVIS by Ankit Jha, https://github.com/ankitjha67/JARVIS, version 1.7.3
(commit 78b6bde). Its README states the MIT license; the text is in LICENSE. It is not made or checked by Ankit Jha.

What was added here: work skills for Claude Code, Cursor and React Native, moving files with undo, resting
while a game runs, and settings for local models only.

The Mac download contains uv by Astral, https://github.com/astral-sh/uv, licensed MIT or Apache-2.0.
The Windows setup file is made with NSIS, https://nsis.sourceforge.io, licensed zlib/libpng.
The licences of the fonts and libraries inside the window are in ui/dist/licences.md.
Python and its packages are not included. They are downloaded from their makers, each under its own licence.

The original is set as the git remote "upstream", so its updates can be merged:

    git fetch upstream
    git merge upstream/master

The automatic checks on GitHub (.github/workflows) were removed: in a private repository they would use up
paid minutes. Run the tests on your own computer instead.
