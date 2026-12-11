# B&S Writer (hosted)

The web version of the Blood & Soil writer: scenes, paths, events, countries and characters for the game's repository,
written by hand. It reads the project from GitHub with the visitor's own token (which never leaves their browser except
to api.github.com), runs the writer's Python in the browser with Pyodide, and saves each change as a commit to the
visitor's own branch, `writer/<login>`, for review.

Built by `pages/build_pages.py` in the B&S Writer tool: don't edit these files here, they are replaced on every build.
