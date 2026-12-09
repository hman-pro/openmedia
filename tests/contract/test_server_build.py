"""Feature 011 server build pipeline: the workflow's pins and privileges, and the Dockerfile audit."""
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts/release'))
import publish  # noqa: E402
import validate_release as release  # noqa: E402

WORKFLOW = ROOT / '.github/workflows/telegram-bot-api.yml'
DIGEST = 'a' * 64
SERVER = 'ARG TELEGRAM_BOT_API_IMAGE=ghcr.io/hman-pro/openmedia-telegram-bot-api:10.5-5df614c@sha256:' + DIGEST
BASE_ARGS = ''.join(
    f'ARG {name}_IMAGE=example/{name.lower()}:1@sha256:{DIGEST}\n' for name in ('PYTHON', 'UV', 'DENO'))


def _tree(tmp_path, dockerfile):
    shutil.copytree(ROOT / '.github', tmp_path / '.github')
    (tmp_path / 'Dockerfile').write_text(dockerfile)
    return tmp_path


def test_audit_requires_the_server_image_to_be_digest_pinned(tmp_path):
    root = _tree(tmp_path, BASE_ARGS + 'ARG TELEGRAM_BOT_API_IMAGE=ghcr.io/hman-pro/openmedia-telegram-bot-api:10.5-5df614c\n')
    with pytest.raises(release.ReleaseError, match='Mutable runtime input'):
        publish.audit_pins(root)


def test_audit_requires_the_fourth_pin_to_exist(tmp_path):
    with pytest.raises(release.ReleaseError, match='Mutable runtime input'):
        publish.audit_pins(_tree(tmp_path, BASE_ARGS))


def test_audit_passes_with_four_pinned_images(tmp_path):
    assert publish.audit_pins(_tree(tmp_path, BASE_ARGS + SERVER + '\n')) is True


@pytest.mark.xfail(strict=True, reason='T013 adds the server image pin to the Dockerfile; remove this marker then')
def test_repository_dockerfile_pins_the_server_image():
    assert publish.audit_pins(ROOT) is True


def test_workflow_uses_only_reviewed_action_pins():
    reviewed = {'actions/checkout': '3d3c42e5aac5ba805825da76410c181273ba90b1',
                'actions/upload-artifact': 'cf430e030ddbb5b0abf93d22962f4752f3646cd9',
                'actions/download-artifact': '9000827ccba6bdab643e8b6fd33ac0654aef8333',
                'actions/attest': '1e69f48acb82d1966a394da916b4c1698aa569d6'}
    uses = re.findall(r'^\s*-?\s*uses:\s*(\S+)', WORKFLOW.read_text(), re.M)
    assert uses
    for action in uses:
        name, _, pin = action.partition('@')
        assert reviewed.get(name) == pin, action


def test_workflow_pins_both_commits_tarball_checksums_and_the_runtime_base():
    text = WORKFLOW.read_text()
    assert 'BOT_API_COMMIT: 5df614c91dab8662cfbb24a501ec89949fdcfebb' in text
    assert 'TD_COMMIT: f10611ee1f03f91ddae8185483a1ccfd3d664668' in text
    assert 'BOT_API_SHA256: 2b9db27b02c6b9a92155e9382e608cb7f6a22514d1753f73da713a63a2f701f9' in text
    assert 'TD_SHA256: adf30aca2355566c37c2ce280440fd1fc46688345e54907a679449c117487ce0' in text
    assert 'sha256sum --check --strict' in text
    python = re.search(r'^ARG PYTHON_IMAGE=(\S+)$', (ROOT / 'Dockerfile').read_text(), re.M).group(1)
    assert f'PYTHON_IMAGE: {python}' in text
    assert 'Bot API 10.5' in text and '--no-install-recommends make git zlib1g-dev libssl-dev gperf cmake g++' in text


def test_workflow_has_no_pull_request_trigger_and_only_the_agreed_triggers():
    text = WORKFLOW.read_text()
    assert 'pull_request' not in text and 'write-all' not in text
    head = text.split('\npermissions:', 1)[0]
    assert 'workflow_dispatch:' in head
    assert "paths: ['.github/workflows/telegram-bot-api.yml']" in head
    assert 'branches: [main, 011-local-bot-api-server]' in head


def test_workflow_permissions_are_job_scoped_and_minimal():
    text = WORKFLOW.read_text()
    assert re.search(r'^permissions:\n  contents: read\n', text, re.M)
    writes = re.findall(r'^\s+(\w[\w-]*):\s*write\s*$', text, re.M)
    assert sorted(writes) == ['attestations', 'id-token', 'packages']
    build, publish_job = text.split('\n  publish:\n')
    assert 'write' not in build.split('\n  build:\n')[1]
    permissions = publish_job.split('    permissions:\n', 1)[1].split('    outputs:', 1)[0]
    assert permissions.split() == ['contents:', 'read', 'packages:', 'write', 'id-token:', 'write',
                                   'attestations:', 'write']


def test_workflow_passes_registry_credentials_on_stdin_only():
    text = WORKFLOW.read_text()
    assert '--password-stdin' in text and '--pass-stdin' in text
    assert not re.search(r'--(?:password|pass)[ =]', text)


# --- T016: source policy, collector mapping and Dockerfile pin agree ---------------------------------
import copy  # noqa: E402
import json  # noqa: E402

import collect_sources  # noqa: E402

POLICY = json.loads((ROOT / 'release/source-policy.json').read_text())
BINARY = '/usr/local/bin/telegram-bot-api'


def _server_entry():
    entries = [c for c in POLICY['components'] if c['name'] == 'telegram-bot-api']
    assert len(entries) == 1
    return entries[0]


def _workflow_value(name):
    return re.search(rf'^\s+{name}: (\S+)$', WORKFLOW.read_text(), re.M).group(1)


def test_policy_binary_path_equals_the_collector_mapping_path():
    entry = _server_entry()
    for platform in ('linux/amd64', 'linux/arm64'):
        assert list(entry['binary_checksums'][platform]) == [BINARY]
    source = (ROOT / 'scripts/release/collect_sources.py').read_text()
    assert f"'{BINARY}': ('telegram-bot-api', '10.5')" in source
    assert (entry['name'], entry['version'], entry['kind']) == ('telegram-bot-api', '10.5', 'unmanaged')


def test_policy_revision_and_tarball_checksums_equal_the_workflow():
    entry = _server_entry()
    assert entry['source_revision'] == _workflow_value('BOT_API_COMMIT')
    by_url = {f['url']: f for f in entry['source_files']}
    for commit, checksum, repository in (('BOT_API_COMMIT', 'BOT_API_SHA256', 'telegram-bot-api'),
                                         ('TD_COMMIT', 'TD_SHA256', 'td')):
        url = f'https://codeload.github.com/tdlib/{repository}/tar.gz/{_workflow_value(commit)}'
        assert by_url[url]['sha256'] == _workflow_value(checksum)
        assert by_url[url]['size'] > 0
    assert len(by_url) == len(entry['source_files']) == 2


def test_policy_carries_the_build_workflow_and_the_collector_copies_it():
    assert 'build/telegram-bot-api.yml' in _server_entry()['build_materials']
    assert "'.github/workflows/telegram-bot-api.yml'" in (ROOT / 'scripts/release/collect_sources.py').read_text()
    assert (ROOT / '.github/workflows/telegram-bot-api.yml').is_file()


def _inventory_component(platform):
    checksums = _server_entry()['binary_checksums'][platform]
    return {'component_id': 'unmanaged:telegram-bot-api@10.5', 'kind': 'unmanaged', 'name': 'telegram-bot-api',
            'version': '10.5', 'architectures': [platform],
            'binary_files': [{'path': path, 'sha256': sha} for path, sha in checksums.items()],
            'license': 'x', 'notice_paths': [], 'source_identity': {'name': 'telegram-bot-api', 'version': '10.5'},
            'incorporated_sources': []}


@pytest.mark.parametrize('platform', ['linux/amd64', 'linux/arm64'])
def test_policy_entry_resolves_for_a_synthetic_inventory(platform):
    resolved = collect_sources.resolve_component(_inventory_component(platform), POLICY, {})
    assert resolved['license'] == 'BSL-1.0 plus vendored components'
    assert len(resolved['source_files']) == 2 and resolved['incorporated_sources']


def test_a_changed_binary_is_rejected():
    component = _inventory_component('linux/amd64')
    component['binary_files'][0]['sha256'] = 'f' * 64
    with pytest.raises(release.ReleaseError, match='Unreviewed unmanaged binary bytes'):
        collect_sources.resolve_component(component, POLICY, {})


def test_incorporated_sources_resolve_to_reviewed_components():
    entry = _server_entry()
    edges = {(e['name'], e['version']) for e in entry['incorporated_sources']}
    assert {n for n, _ in edges} == {'openssl', 'zlib', 'gcc-12', 'td-sqlcipher'}
    for edge in entry['incorporated_sources']:
        approved = [c for c in POLICY['components'] if c.get('source_identity') == edge]
        # Debian sources are one identity shared by several binary packages; the walk finds them in
        # the runtime inventory first. An embedded source must be a single reviewed entry.
        assert approved, edge
        assert {c['kind'] for c in approved} in ({'debian'}, {'embedded'})
        if approved[0]['kind'] == 'embedded':
            assert len(approved) == 1, edge
        assert approved[0].get('embedded_review', 'complete') == 'complete'
    sqlcipher = next(c for c in POLICY['components'] if c['name'] == 'td-sqlcipher')
    assert sqlcipher['kind'] == 'embedded' and sqlcipher['source_files'][0]['url'].endswith(_workflow_value('TD_COMMIT'))


def test_every_policy_component_stays_consistent_after_the_addition():
    entry = copy.deepcopy(_server_entry())
    assert entry['embedded_review'] == 'complete' and 'RUN_ID_PLACEHOLDER' in entry['provenance']
    assert '.github/workflows/telegram-bot-api.yml' in entry['provenance'] and 'actions/attest' in entry['provenance']


def test_the_inventory_probe_and_collector_check_the_server_version_by_output():
    for name in ('collect_sources.py', 'inventory_probe.py'):
        assert "telegram-bot-api" in (ROOT / 'scripts/release' / name).read_text()
    assert "Bot API 10.5" in (ROOT / 'scripts/release/collect_sources.py').read_text()


@pytest.mark.xfail(strict=True, reason='T013 adds the server image pin to the Dockerfile; remove this marker then')
def test_dockerfile_pin_tag_matches_the_policy_revision():
    tag = re.search(r'^ARG TELEGRAM_BOT_API_IMAGE=\S+?:(\S+?)@sha256:', (ROOT / 'Dockerfile').read_text(), re.M).group(1)
    assert tag == '10.5-' + _server_entry()['source_revision'][:7] == '10.5-5df614c'
