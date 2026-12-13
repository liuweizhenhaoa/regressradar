from backend.acceptance import annotate, is_skeleton
from backend.report import render_report


def test_skeleton_marker_and_explicit_override():
    assert is_skeleton({'tags': ['断言待校验']})
    assert is_skeleton({'tags': ['骨架用例']})
    assert not is_skeleton({'tags': ['smoke']})
    assert not is_skeleton({'tags': ['断言待校验'], 'acceptanceBasis': True})
    assert is_skeleton({'acceptanceBasis': False})


def test_acceptance_stats_exclude_skeleton_results_and_steps():
    run = {
        'id': 'run-1', 'name': 'mixed', 'status': 'failed',
        'stats': {'total': 3, 'passed': 2, 'failed': 1, 'blocked': 0, 'skipped': 0},
        'snapshot': {'cases': [
            {'id': 'good', 'tags': ['smoke']},
            {'id': 'bad', 'tags': ['smoke']},
            {'id': 'skeleton', 'tags': ['断言待校验']},
        ]},
        'results': [
            {'id': 'r1', 'caseId': 'good', 'name': 'good', 'status': 'passed'},
            {'id': 'r2', 'caseId': 'bad', 'name': 'bad', 'status': 'failed'},
            {'id': 'r3', 'caseId': 'skeleton', 'name': 'skeleton', 'status': 'failed',
             'steps': [{'caseId': 'skeleton', 'name': 'step', 'status': 'failed'}]},
        ],
    }
    actual = annotate(run)
    assert actual['acceptanceStats'] == {
        'total': 2, 'passed': 1, 'failed': 1, 'blocked': 0, 'skipped': 0,
        'excluded': 1, 'skeletonTotal': 1, 'skeletonCaseIds': ['skeleton'], 'passRate': 50.0,
        'rawTotal': 3, 'rawPassRate': 66.7,
    }
    assert actual['results'] == run['results']


def test_report_states_skeleton_is_not_acceptance_basis():
    run = {
        'id': 'run-1', 'name': 'mixed', 'status': 'failed',
        'stats': {'total': 1, 'passed': 0, 'failed': 1, 'blocked': 0, 'skipped': 0},
        'snapshot': {'cases': [{'id': 'skeleton', 'tags': ['断言待校验']}]},
        'results': [{'id': 'r1', 'caseId': 'skeleton', 'name': 'skeleton', 'status': 'failed',
                     'assertions': [], 'logs': []}],
        'logs': [],
    }
    actual = annotate(run)
    markdown = render_report(actual, 'md', case_index={'skeleton': {'moduleId': None, 'capability': None, 'system': None,
                                                                   'skeleton': True}})
    html = render_report(actual, 'html', case_index={'skeleton': {'moduleId': None, 'capability': None, 'system': None,
                                                                 'skeleton': True}})
    assert '不作为验收依据' in markdown
    assert '验收通过率（不含骨架用例）' in markdown
    assert '骨架用例' in html and '验收通过率' in html
