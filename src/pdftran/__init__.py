"""PDFTran: PDF → Traditional Chinese AsciiDoc translator with a side-by-side viewer."""

from importlib.metadata import PackageNotFoundError, version as _dist_version

try:
    # pyproject.toml is the single source of truth; the frozen app ships the metadata (see packaging/PDFTran.spec)
    __version__ = _dist_version("pdftran")
except PackageNotFoundError:  # running from a source tree that was never installed
    __version__ = "dev"
