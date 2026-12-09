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
