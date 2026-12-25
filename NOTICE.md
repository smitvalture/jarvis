# Where this comes from

This is a private copy of JARVIS by Ankit Jha, https://github.com/ankitjha67/JARVIS, version 1.7.3
(commit 78b6bde). Its README states the MIT license. The full history is kept, so every line shows who wrote it.

What was added here: work skills for Claude Code, Cursor and React Native, moving files with undo, resting
while a game runs, and settings for local models only.

The Mac download contains uv by Astral, https://github.com/astral-sh/uv, licensed MIT or Apache-2.0.
The Windows setup file is made with NSIS, https://nsis.sourceforge.io, licensed zlib/libpng.

The original is set as the git remote "upstream", so its updates can be merged:

    git fetch upstream
    git merge upstream/master

The automatic checks on GitHub (.github/workflows) were removed: in a private repository they would use up
paid minutes. Run the tests on your own computer instead.
