"""Feature 011: the installed Compose file, its env example and the Dockerfile for local mode."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = (ROOT / 'deploy/compose.yaml').read_text()
ENV_EXAMPLE = (ROOT / 'deploy/deploy.env.example').read_text()
DOCKERFILE = (ROOT / 'Dockerfile').read_text()


def test_work_volume_is_named_and_mounted():
    assert '      - openmedia-work:/var/lib/openmedia/work\n' in COMPOSE
    assert re.search(r'^volumes:\n  openmedia-work:\n?$', COMPOSE, re.M)


def test_credential_directory_is_a_read_only_bind_next_to_the_compose_file():
    # Relative to the compose file's directory, which is the updater's deploy_dir, so the bot and
    # the updater can never look at different credential directories.
    assert '      - ./telegram-api:/run/openmedia/telegram-api:ro\n' in COMPOSE
    assert 'OPENMEDIA_TELEGRAM_API_HOST_DIR' not in COMPOSE


def test_compose_bind_source_is_the_directory_the_updater_checks(tmp_path):
    import sys
    sys.path.insert(0, str(ROOT / 'deploy/updater'))
    from openmedia_updater.compose import Deployment
    sources = [line.split(':')[0].strip()[2:] for line in COMPOSE.splitlines()
               if line.strip().endswith(':/run/openmedia/telegram-api:ro')]
    assert sources == ['./telegram-api']
    (tmp_path / 'telegram-api').mkdir()
    (tmp_path / 'telegram-api' / 'api_id').write_text('1')
    (tmp_path / 'compose.yaml').write_text('name: openmedia\n')
    (tmp_path / 'deploy.env').write_text('OPENMEDIA_IMAGE=x\n')
    deployment = Deployment(tmp_path)
    assert deployment.local_mode() is True
    (tmp_path / 'telegram-api' / 'api_id').unlink()
    assert deployment.local_mode() is False


def test_credential_is_never_a_compose_secret():
    top = COMPOSE.split('\nsecrets:\n', 1)[1]
    assert re.findall(r'^  (\w+):$', top, re.M) == ['telegram_bot_token']
    service_secrets = COMPOSE.split('    secrets:\n', 1)[1].split('    volumes:', 1)[0]
    assert service_secrets.split() == ['-', 'telegram_bot_token']
    code = '\n'.join(line for line in COMPOSE.splitlines() if not line.lstrip().startswith('#'))
    assert 'api_id' not in code and 'api_hash' not in code


def test_shared_variables_keep_hosted_defaults_and_no_local_default_leaks():
    assert 'OPENMEDIA_MAX_FILE_BYTES: ${OPENMEDIA_MAX_FILE_BYTES:-50000000}' in COMPOSE
    assert 'OPENMEDIA_WORKSPACE_BYTES: ${OPENMEDIA_WORKSPACE_BYTES:-134217728}' in COMPOSE
    assert 'OPENMEDIA_WORK_DIR: /tmp/openmedia' in COMPOSE
    local_lines = [line.strip() for line in COMPOSE.splitlines()
                   if 'OPENMEDIA_LOCAL' in line and not line.lstrip().startswith('#')]
    assert local_lines == [
        'OPENMEDIA_LOCAL_MAX_FILE_BYTES: ${OPENMEDIA_LOCAL_MAX_FILE_BYTES:-}',
        'OPENMEDIA_LOCAL_WORKSPACE_BYTES: ${OPENMEDIA_LOCAL_WORKSPACE_BYTES:-}',
    ]


def test_env_example_documents_local_limits_commented_out():
    for name in ('OPENMEDIA_LOCAL_MAX_FILE_BYTES', 'OPENMEDIA_LOCAL_WORKSPACE_BYTES'):
        assert re.search(rf'^# {name}=\d+$', ENV_EXAMPLE, re.M)
        assert not re.search(rf'^{name}=', ENV_EXAMPLE, re.M)


def test_dockerfile_prepares_the_local_work_directory_for_uid_10001():
    assert 'mkdir -p /var/log/openmedia /var/lib/openmedia/work' in DOCKERFILE
    assert 'chown 10001:10001 /var/lib/openmedia/work' in DOCKERFILE
    assert 'chmod 0700 /var/lib/openmedia/work' in DOCKERFILE
    assert 'OPENMEDIA_LOCAL_WORK_DIR=/var/lib/openmedia/work' in DOCKERFILE


def test_local_limits_reach_the_container_and_stay_empty_by_default():
    # Empty means "use the code default" (2 x cap x workers for the workspace).
    assert 'OPENMEDIA_LOCAL_MAX_FILE_BYTES: ${OPENMEDIA_LOCAL_MAX_FILE_BYTES:-}' in COMPOSE
    assert 'OPENMEDIA_LOCAL_WORKSPACE_BYTES: ${OPENMEDIA_LOCAL_WORKSPACE_BYTES:-}' in COMPOSE
