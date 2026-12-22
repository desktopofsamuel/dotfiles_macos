#!/usr/bin/env python3
"""Copy gitignored local files (env, keys, .worktreeinclude) into a new worktree."""
from fnmatch import fnmatch
from pathlib import Path
import os
import shutil
import subprocess
import sys

NULL_SHA = set('0')
MAX_BYTES = 2 * 1024 * 1024
DEFAULT_PATTERNS = (
    '.env',
    '.env.*',
    '.dev.vars',
    '.dev.vars.*',
    '.envrc',
    '*.pem',
    '*.key',
    '*.p12',
    '*.pfx',
)
SKIP_DIR_NAMES = {
    '.git',
    'node_modules',
    '.venv',
    'venv',
    'dist',
    'build',
    '.next',
    '.nuxt',
    '.output',
    '.turbo',
    '.cache',
    'coverage',
    '__pycache__',
    'vendor',
    'target',
    '.pnpm-store',
    '.yarn',
}


def git(args, cwd=None):
    result = subprocess.run(
        ['git', *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f'git {" ".join(args)} failed')
    return result.stdout


def is_null_sha(value):
    return bool(value) and set(value) <= NULL_SHA


def posix(path):
    return str(path).replace('\\', '/')


def is_inside(root, candidate):
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return False


def worktree_paths():
    paths = []
    for line in git(['worktree', 'list', '--porcelain']).splitlines():
        if line.startswith('worktree '):
            paths.append(Path(line[9:]).resolve())
    return paths


def load_patterns(*roots):
    patterns = list(DEFAULT_PATTERNS)
    seen = set(patterns)
    for root in roots:
        include = root / '.worktreeinclude'
        if not include.is_file() or include.is_symlink():
            continue
        for raw in include.read_text(encoding='utf-8').splitlines():
            line = raw.strip()
            if not line or line.startswith('#') or line.startswith('!'):
                continue
            if line not in seen:
                seen.add(line)
                patterns.append(line)
    return patterns


def matches_pattern(relative, pattern):
    relative = posix(relative).lstrip('/')
    name = Path(relative).name
    pattern = posix(pattern).strip()
    if not pattern or pattern.endswith('/'):
        return False
    if pattern.startswith('/'):
        pattern = pattern[1:]
        return relative == pattern or fnmatch(relative, pattern)
    if '/' in pattern:
        return relative == pattern or fnmatch(relative, pattern)
    return name == pattern or fnmatch(name, pattern)


def is_ignored(root, relative):
    result = subprocess.run(
        ['git', 'check-ignore', '-q', '--', relative],
        cwd=root,
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def matching_ignored_files(root, patterns):
    root = Path(root).resolve()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath).resolve()
        if not is_inside(root, current):
            dirnames.clear()
            continue
        dirnames[:] = [name for name in dirnames if name not in SKIP_DIR_NAMES]
        rel_dir = current.relative_to(root)
        for name in filenames:
            path = current / name
            if path.is_symlink() or not path.is_file():
                continue
            relative = posix(name if str(rel_dir) == '.' else rel_dir / name)
            if not any(matches_pattern(relative, pattern) for pattern in patterns):
                continue
            if is_ignored(root, relative):
                yield relative


def copy_file(source_root, dest_root, relative):
    source_root = source_root.resolve()
    dest_root = dest_root.resolve()
    source = (source_root / relative).resolve()
    dest = (dest_root / relative).resolve()
    if not is_inside(source_root, source) or not is_inside(dest_root, dest):
        return False
    if source.is_symlink() or not source.is_file():
        return False
    if dest.exists() or dest.is_symlink():
        return False
    if source.stat().st_size > MAX_BYTES:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, dest)
    return True


def sync_into(dest, sources=None, patterns=None):
    dest = dest.resolve()
    sources = [path.resolve() for path in (sources or worktree_paths()) if path.resolve() != dest]
    if not sources:
        return []
    patterns = patterns or load_patterns(dest, *sources)
    copied = []
    seen = set()
    for source in sources:
        for relative in matching_ignored_files(source, patterns):
            if relative in seen:
                continue
            seen.add(relative)
            if copy_file(source, dest, relative):
                copied.append(relative)
    return copied


def should_copy(argv, dest):
    if argv[:1] == ['--sync']:
        return True
    prev = argv[0] if len(argv) > 0 else ''
    flag = argv[2] if len(argv) > 2 else '1'
    if flag != '1' or not is_null_sha(prev):
        return False
    trees = worktree_paths()
    return bool(trees) and dest.resolve() != trees[0]


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        dest = Path(git(['rev-parse', '--show-toplevel']).strip())
        if not should_copy(argv, dest):
            return 0
        copied = sync_into(dest)
        if copied:
            print(f'worktree-copy-env: copied {len(copied)} gitignored file(s)', file=sys.stderr)
            for relative in copied:
                print(f'  {relative}', file=sys.stderr)
    except Exception as error:
        print(f'worktree-copy-env: {error}', file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
