Release Procedures
==================

This document describes how a new release of SoCo is made. Releases are made
with the ``dev_tools/release.py`` script, which takes a maintainer through a
release from the version bump to the GitHub release. It runs the routine steps
itself and asks before anything that can't be undone (pushes, tags, the PyPI
upload, the GitHub release). Full details, including requirements,
troubleshooting and how to resume an interrupted release, are in
`dev_tools/README.md
<https://github.com/SoCo/SoCo/blob/master/dev_tools/README.md>`_.

Version numbers follow `semantic versioning <https://semver.org/>`_. Tag names
are prefixed with ``v``.


Kinds of release
----------------

* **Main release** (``X.Y.0``), made from ``master``. This also creates the
  ``vX.Y.fixes`` branch and starts the next development version
  (``X.Y+1.0-dev``) on ``master``.

* **Fix release** (``X.Y.N``), made from the ``vX.Y.fixes`` branch, with fixes
  cherry-picked from ``master``.


Requirements
------------

* Push access to ``SoCo/SoCo``, with your clone's ``origin`` pointing at it.

* The `GitHub CLI <https://cli.github.com/>`_ (``gh``), installed and logged in.

* ``build`` and ``twine``, from ``pip install -r requirements-dev.txt``.

* PyPI upload rights for ``soco``, with credentials configured as twine
  expects. The script never handles credentials itself.


Making a release
----------------

Before releasing, check that continuous integration passes. CI runs on GitHub
Actions (see ``.github/workflows/``) for every push and pull request to
``master`` and the ``vX.Y.fixes`` branches, on all supported versions of
Python.

Run the script from the repository root. Start with ``--dry-run``, which runs
the pre-flight checks and lists the steps that would be run, without changing
anything:

.. code-block:: bash

    python dev_tools/release.py main X.Y.0 --dry-run
    python dev_tools/release.py main X.Y.0

    python dev_tools/release.py fix X.Y.N --dry-run
    python dev_tools/release.py fix X.Y.N

For a **main release**, the script:

1. Adds the release notes, ``doc/releases/X.Y.0.rst``, lists them in
   ``doc/releases/index.rst``, sets ``__version__`` to ``X.Y.0`` and commits
   these as ``Release vX.Y.0``. The generated notes are short and point to the
   GitHub release; to write your own notes instead, create the file before
   running the script (an existing file is never overwritten).
2. Pushes ``master``.
3. Tags the release commit as ``vX.Y.0`` and pushes the tag.
4. Builds the sdist and wheel from a clean checkout of the tag.
5. Uploads them to PyPI with twine.
6. Creates the GitHub release with auto-generated notes.
7. Creates the ``vX.Y.fixes`` branch from the tag and pushes it.
8. Sets ``__version__`` on ``master`` to ``X.Y+1.0-dev``, commits and pushes.

For a **fix release**, the script lists the commits on ``master`` that have no
equivalent on the fixes branch and waits while you cherry-pick the fixes you
want. It then sets ``__version__`` to ``X.Y.N``, commits it as
``Bump version to vX.Y.N``, pushes the fixes branch, and tags, builds, uploads
and creates the GitHub release as in main release steps 3–6.

If the script stops for any reason, fix the cause and run the same command
again: each step checks the real state of the repository, GitHub and PyPI, and
skips itself if it is already done.
