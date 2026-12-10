import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config
from backend.gitdiff import GitDiffError, read_diff


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True, check=True)
    return completed.stdout


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / 'service'
    repo.mkdir()
    _git(repo, 'init', '-b', 'main')
    _git(repo, 'config', 'user.email', 'test@example.com')
    _git(repo, 'config', 'user.name', 'Test')
    (repo / 'orders').mkdir()
    (repo / 'orders' / 'app.py').write_text('def list_orders():\n    return []\n', encoding='utf-8')
    (repo / 'README.md').write_text('base\n', encoding='utf-8')
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-m', 'base')
    _git(repo, 'checkout', '-b', 'feature/order-filter')
    (repo / 'orders' / 'app.py').write_text(
        'def list_orders(status=None):\n    return [status]\n', encoding='utf-8')
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-m', 'filter orders')
    _git(repo, 'checkout', 'main')
    (repo / 'README.md').write_text('main only\n', encoding='utf-8')
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-m', 'main only change')
    return repo


def test_diff_uses_branch_range_not_full_worktree(tmp_path):
    repo = _repo(tmp_path)

    result = read_diff(str(repo), 'main', 'feature/order-filter')

    assert result['fileCount'] == 1
    assert 'orders/app.py' in result['diff']
    assert 'list_orders(status=None)' in result['diff']
    # main 上独有的 README 改动不应进入 feature 范围。
    assert 'README.md' not in result['diff']
    assert result['headRef'] == 'feature/order-filter'


def test_diff_accepts_commit_hashes(tmp_path):
    repo = _repo(tmp_path)
    base = _git(repo, 'rev-parse', 'main').strip()
    head = _git(repo, 'rev-parse', 'feature/order-filter').strip()

    result = read_diff(str(repo), base, head)

    assert 'orders/app.py' in result['diff']


def test_empty_head_compares_against_working_tree(tmp_path):
    repo = _repo(tmp_path)
    (repo / 'orders' / 'app.py').write_text('def changed():\n    return 1\n', encoding='utf-8')

    result = read_diff(str(repo), 'feature/order-filter', '')

    assert result['headRef'] is None
    assert 'def changed' in result['diff']


def test_invalid_ref_and_non_repository_are_rejected(tmp_path):
    repo = _repo(tmp_path)
    with pytest.raises(GitDiffError, match='起始分支'):
        read_diff(str(repo), 'no-such-branch', 'feature/order-filter')
    with pytest.raises(GitDiffError, match='不能以 - 开头'):
        read_diff(str(repo), '-p', 'HEAD')
    with pytest.raises(GitDiffError, match='不是 git 仓库'):
        read_diff(str(tmp_path), 'HEAD', 'HEAD')


def test_size_limit_rejects_oversized_diff(tmp_path):
    repo = _repo(tmp_path)
    with pytest.raises(GitDiffError, match='超过上限'):
        read_diff(str(repo), 'main', 'feature/order-filter', max_bytes=1)


def test_git_diff_endpoint_returns_scoped_diff(tmp_path):
    repo = _repo(tmp_path)
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        response = client.post('/api/git/diff', json={
            'repoPath': str(repo), 'baseRef': 'main', 'headRef': 'feature/order-filter'})
        assert response.status_code == 200
        body = response.json()
        assert body['fileCount'] == 1
        assert 'orders/app.py' in body['diff']
        assert body['range'].startswith('main...feature/order-filter')

        missing = client.post('/api/git/diff', json={
            'repoPath': str(repo), 'baseRef': 'missing', 'headRef': 'main'})
        assert missing.status_code == 400
        assert '起始分支' in missing.json()['detail']


def test_change_can_persist_git_scope_fields(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        created = client.post('/api/changes', json={
            'title': '订单过滤', 'repoPath': '/tmp/repo', 'baseRef': 'main',
            'headRef': 'feature/order-filter'}).json()
        assert created['repoPath'] == '/tmp/repo'
        assert created['baseRef'] == 'main'
        assert created['headRef'] == 'feature/order-filter'
        assert client.get('/api/changes/' + created['id']).json()['baseRef'] == 'main'
