# Dependency management

Goal: **reproducible, long-term stable installs**, not the newest packages.

## Files

| File | Purpose |
|---|---|
| `requirements.txt` | Direct dependencies, exact `==` pins (textual, rich, pymodbus, pyserial) |
| `requirements-lock.txt` | Complete resolved set incl. transitive packages, exact versions **and sha256 hashes**. The setup manager installs and verifies against this file only. |
| `tools/lock-constraints.txt` | Holds transitive packages on mature versions when the lock is regenerated |
| `CHANGELOG.md` | Every dependency change is recorded under *Dependencies* |

Rules:

* Only exact pins (`==`). No `>=`, `~=` or unpinned names - `parse_requirements()`
  rejects them and a unit test checks both files.
* Every lock entry carries hashes; installs use `--require-hashes --no-deps
  --only-binary=:all:` so pip can neither substitute nor upgrade anything.
* Normal startup **never** installs, upgrades or contacts the network when the
  environment is valid.
* The installed version of each package is compared with the lock (not just
  "can it be imported").

## Python version policy

Minimum 3.11 (`MIN_PYTHON` in `modbus_utility/setup/platform_detector.py`).
Tested set: `TESTED_PYTHON` in the same file - currently 3.11, 3.12, 3.13, 3.14.
Add a version there only after running the full test suite on it.

## When to update

Only for: a security issue, a critical bug affecting the app, a needed feature,
or an OS/Python compatibility problem. Routine "bump to latest" is not a reason.

## Update procedure

1. Create a branch, e.g. `deps/pymodbus-3.16.4`.
2. Edit the pin in `requirements.txt` (and/or `tools/lock-constraints.txt` for a
   transitive package). Check the release on PyPI: not yanked, `requires_python`
   covers 3.11, release notes read, ideally a few weeks old.
3. Regenerate the lock in a throw-away venv (Python 3.11, the minimum):
   ```sh
   python3.11 -m venv /tmp/lockenv
   /tmp/lockenv/bin/pip install pip-tools==7.5.2 pip-audit
   /tmp/lockenv/bin/pip-compile --generate-hashes --strip-extras --no-header \
       --allow-unsafe -c tools/lock-constraints.txt \
       -o /tmp/lock.txt requirements.txt
   /tmp/lockenv/bin/pip-audit --no-deps --disable-pip -r /tmp/lock.txt
   ```
   Then replace the package section of `requirements-lock.txt` with `/tmp/lock.txt`
   (keep the header comment, update its date/tool versions).
4. Confirm every package still ships a `py3-none-any` wheel (keeps the lock
   identical on Windows, x86_64 and ARM). If not, the lock must be checked on
   each platform.
5. Rebuild and test on every tested Python:
   ```sh
   for v in 3.11 3.12 3.13 3.14; do
     rm -rf .venv && MODBUS_UTILITY_PYTHON=python$v ./run.sh --yes --no-launch &&
     .venv/bin/python -m unittest discover -s tests -t . || break
   done
   ```
   Plus a manual UI check on Windows and a Raspberry Pi when possible.
6. Record the change in `CHANGELOG.md` (*Dependencies*: old → new, reason).
7. Open a PR. Users get the change on their next start: the setup manager
   detects the version difference and asks before installing.

## Current lock (0.1.0)

See the table in `CHANGELOG.md`. Selection notes:

* **rich 14.3.4** instead of 15.0.0: a new major version released days after
  14.3.4; textual 8.2.8 only needs `rich>=14.2.0`.
* **pymodbus 3.16.2**: 3.16.0 was yanked; 3.16.x contains several serial/RTU
  reliability fixes useful for scanning; 3.16.3 was only days old at lock time.
* **pygments 2.20.0**: 2.19.2 is affected by PYSEC-2026-2987.
* Transitive packages were held at mature releases via `tools/lock-constraints.txt`.
