try:
    from importlib.metadata import version as _pkg_version

    __version__ = _pkg_version("bindarr")
except Exception:
    # Source checkouts that haven't been pip-installed (e.g. some test
    # invocations against the working tree) won't have package metadata.
    __version__ = "0.0.0+unknown"
