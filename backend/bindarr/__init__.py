import re as _re

# pip writes a version like 0.8.0-beta.1 as 0.8.0b1. Bindarr gives it back in
# the tag's form, so the sidebar, the API and the update check (which compares
# it with GitHub's release tags) all say 0.8.0-beta.1.
_PRE = {"a": "alpha", "b": "beta", "rc": "rc"}


def _tag_form(version: str) -> str:
    m = _re.fullmatch(r"(\d+\.\d+\.\d+)(a|b|rc)(\d+)", version)
    return f"{m[1]}-{_PRE[m[2]]}.{m[3]}" if m else version


try:
    from importlib.metadata import version as _pkg_version

    __version__ = _tag_form(_pkg_version("bindarr"))
except Exception:
    # Source checkouts that haven't been pip-installed (e.g. some test
    # invocations against the working tree) won't have package metadata.
    __version__ = "0.0.0+unknown"
