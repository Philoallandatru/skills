"""Decide whether a repo-relative POSIX path holds countable source text."""

from __future__ import annotations

from pathlib import PurePosixPath

# Extensions (lowercase) of text files whose lines count as source. Anything
# not listed here — markdown, images, archives, and other binary files — is
# treated as non-source.
SOURCE_SUFFIXES = frozenset({
    # Major programming languages. Test files share these extensions and are
    # therefore included automatically.
    ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx",
    ".cs", ".fs", ".fsi", ".fsx", ".vb",
    ".go",
    ".java", ".kt", ".kts",
    ".scala",
    ".rs",
    ".swift",
    ".dart",
    ".py", ".pyw", ".pyi", ".pyx", ".pxd", ".pxi",
    ".rb", ".rake", ".gemspec",
    ".php", ".phtml",
    ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
    ".lua",
    ".pl", ".pm",
    ".r",
    ".jl",
    ".hs", ".lhs",
    ".erl", ".hrl",
    ".ex", ".exs",
    ".clj", ".cljs", ".cljc", ".edn",
    ".groovy", ".gradle",
    ".ml", ".mli",
    ".m", ".mm",
    ".asm", ".s",
    # Shell scripts.
    ".sh", ".bash", ".zsh", ".fish",
    ".ps1", ".psm1", ".psd1",
    ".bat", ".cmd",
    # SQL.
    ".sql",
    # HTML and CSS.
    ".html", ".htm", ".xhtml",
    ".css", ".scss", ".sass", ".less", ".styl", ".stylus",
    # Frontend components and templates.
    ".vue", ".svelte",
    # Interface definitions and hardware description languages.
    ".proto",
    ".v", ".sv", ".svh", ".vhd", ".vhdl",
    # Data and configuration.
    ".json", ".jsonc", ".yaml", ".yml", ".toml", ".xml", ".xsl", ".xslt",
})

# Build files that carry no extension.
SOURCE_FILENAMES = frozenset({
    "makefile", "gnumakefile", "dockerfile", "containerfile", "jenkinsfile",
})

# Directory components that disqualify a path outright.
EXCLUDED_DIRS = frozenset({
    ".git", ".qwen", ".opencode", "node_modules", "vendor", "dist", "build", "target",
    "generated", ".venv", "__pycache__",
})

# Lockfiles that would otherwise match a source extension.
EXCLUDED_FILENAMES = frozenset({
    "package-lock.json", "npm-shrinkwrap.json", "go.sum",
    "pnpm-lock.yaml", "pnpm-lock.yml",
})

# Lockfile, generated, and minified/bundled suffixes.
EXCLUDED_SUFFIXES = (".lock", ".min.js", ".min.css", ".pb.go", "_pb2.py", ".map")

# Infix that marks "*.generated.*" files.
GENERATED_INFIX = ".generated."


def is_source(path: str) -> bool:
    """Return True if *path* is countable source text.

    *path* is a repo-relative path using POSIX separators. Matching is
    case-insensitive.
    """
    pure = PurePosixPath(path)

    if any(part.lower() in EXCLUDED_DIRS for part in pure.parts):
        return False

    name = pure.name.lower()

    if name in EXCLUDED_FILENAMES or name.endswith(EXCLUDED_SUFFIXES):
        return False
    if GENERATED_INFIX in name:
        return False

    return name in SOURCE_FILENAMES or pure.suffix.lower() in SOURCE_SUFFIXES
