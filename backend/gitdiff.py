"""按 git 分支/提交范围读取变更 diff，供变更分析限定测试范围。

只执行只读 git 命令（rev-parse / diff），不写仓库、不调用 shell；
所有 ref 先经 rev-parse 校验，避免把任意参数传给 git。
"""
from __future__ import annotations

import subprocess
from pathlib import Path


class GitDiffError(Exception):
    """仓库不可用、ref 非法或 diff 超出上限等可预期的用户错误。"""


MAX_DIFF_BYTES = 1_000_000
GIT_TIMEOUT_SECONDS = 30


def _run_git(repo: Path, args: list[str]) -> str:
    try:
        completed = subprocess.run(
            ['git', '-C', str(repo), *args],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitDiffError('未找到 git 命令，请先安装 git。') from exc
    except subprocess.TimeoutExpired as exc:
        raise GitDiffError('git 命令执行超时，请缩小提交范围后重试。') from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or '').strip()
        raise GitDiffError(detail or 'git 命令执行失败。')
    return completed.stdout


def resolve_repository(repo_path: str) -> Path:
    """解析仓库根目录；接受子目录，统一返回 git toplevel。"""
    if not repo_path or not repo_path.strip():
        raise GitDiffError('请填写代码仓库路径。')
    candidate = Path(repo_path.strip()).expanduser()
    try:
        candidate = candidate.resolve()
    except OSError as exc:
        raise GitDiffError('仓库路径无法解析：%s' % exc) from exc
    if not candidate.is_dir():
        raise GitDiffError('仓库路径不存在或不是目录：%s' % candidate)
    try:
        toplevel = _run_git(candidate, ['rev-parse', '--show-toplevel']).strip()
    except GitDiffError as exc:
        raise GitDiffError('该路径不是 git 仓库：%s' % candidate) from exc
    if not toplevel:
        raise GitDiffError('该路径不是 git 仓库：%s' % candidate)
    return Path(toplevel).resolve()


def resolve_commit(repo: Path, ref: str, label: str) -> str:
    value = (ref or '').strip()
    if not value:
        raise GitDiffError('请填写%s（分支名或 commit）。' % label)
    if value.startswith('-'):
        raise GitDiffError('%s不能以 - 开头。' % label)
    try:
        commit = _run_git(repo, ['rev-parse', '--verify', '--quiet', '--end-of-options',
                                 value + '^{commit}']).strip()
    except GitDiffError as exc:
        raise GitDiffError('%s不存在或不是提交：%s' % (label, value)) from exc
    return commit


def read_diff(repo_path: str, base_ref: str, head_ref: str = 'HEAD',
              max_bytes: int = MAX_DIFF_BYTES) -> dict:
    """读取 base...head 的合并基 diff；head 为空时对比工作区。"""
    repo = resolve_repository(repo_path)
    base = resolve_commit(repo, base_ref, '起始分支/提交')
    head_value = (head_ref or '').strip()
    if head_value:
        head = resolve_commit(repo, head_value, '结束分支/提交')
        args = ['diff', '--no-ext-diff', '--no-color', '--find-renames', '--unified=3',
                '%s...%s' % (base, head), '--']
        description = '%s...%s' % (base_ref.strip(), head_value)
    else:
        # 只填起始点：对比当前工作区（不含未跟踪文件），便于本地改动尚未提交时分析。
        args = ['diff', '--no-ext-diff', '--no-color', '--find-renames', '--unified=3',
                base, '--']
        description = '%s...工作区' % base_ref.strip()
    diff = _run_git(repo, args)
    encoded_size = len(diff.encode('utf-8'))
    if encoded_size > max_bytes:
        raise GitDiffError('diff 大小 %d 字节，超过上限 %d 字节；请缩小分支/提交范围。'
                           % (encoded_size, max_bytes))
    files = [line[len('diff --git '):] for line in diff.splitlines()
             if line.startswith('diff --git ')]
    return {
        'repoPath': str(repo),
        'baseRef': base_ref.strip(),
        'headRef': head_value or None,
        'range': description,
        'fileCount': len(files),
        'size': encoded_size,
        'diff': diff,
    }
