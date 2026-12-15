"""Sphinx configuration for the cyborg man page."""

from importlib.metadata import version as pkg_version

project = "cyborg"
author = "Sheldon McGrandle"
release = pkg_version("cyborg")

extensions = ["myst_parser", "sphinx_click"]
source_suffix = {".rst": "restructuredtext", ".md": "markdown"}

root_doc = "index"
exclude_patterns = ["_build"]

man_pages = [
    (
        "cli",
        "cyborg",
        "BorgBackup backup automation CLI",
        ["Sheldon McGrandle"],
        1,
    ),
]
