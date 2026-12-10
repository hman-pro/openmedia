#!/usr/bin/env python3
"""Cut the next preview release from main: check, sign, push and watch; standard library only.

Run it from a clean checkout of main:  python3 scripts/release/cut.py [VERSION]

Release tags are permanent (the tag rulesets forbid moving or deleting them), so a release
that fails after the push spends its version number. Every check that can fail in
release.yml for a reason already visible on main is therefore done here first:

1. HEAD is origin/main, the tree is clean and neither tag of the pair exists yet.
2. The CI run for HEAD's push to main passed (it is waited for while still running).
3. The newest sources job that ran on main passed within 7 days, and no release input
   changed between its commit and HEAD. Application changes skip the 20-minute sources job, so an older pass
   still proves HEAD's third-party sources resolve; Debian moving on is what the 7 days
   (and the weekly scheduled CI run) bound.

Then it shows what it will tag, asks for the version to be typed back, creates the
SSH-signed tag pair, verifies both signatures, pushes both in one atomic push and watches
release.yml.
"""
from __future__ import annotations
import datetime
import json
import re
import subprocess
import sys
import time

from ci_changes import release_inputs

# Canonical numbers only: release.yml's semver rule rejects leading zeros after the push.
PREVIEW = re.compile(r'v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)-preview\.(0|[1-9]\d*)')
MAIN_EVENTS = ('push', 'schedule', 'workflow_dispatch')
SOURCES_MAX_AGE = datetime.timedelta(days=7)
CI = 'ci.yml'
RELEASE = 'release.yml'
SOURCES_HINT = f'Run them now (about 25 minutes), then run this again:  gh workflow run {CI} --ref main'


def next_version(tags):
    previews = [tuple(int(part) for part in match.groups()) for match in map(PREVIEW.fullmatch, tags) if match]
    if not previews:
        raise SystemExit('No preview tag found; name the version explicitly')
    major, minor, patch, number = max(previews)
    return f'v{major}.{minor}.{patch}-preview.{number + 1}'


def version_problem(version, tags):
    """Why `version` cannot be cut after the existing `tags`, or None."""
    match = PREVIEW.fullmatch(version)
    if not match:
        return f'{version} is not a vX.Y.Z-preview.N version'
    newest = max((tuple(int(part) for part in m.groups()) for m in map(PREVIEW.fullmatch, tags) if m), default=None)
    if newest and tuple(int(part) for part in match.groups()) <= newest:
        return f'{version} is not after the newest preview v{newest[0]}.{newest[1]}.{newest[2]}-preview.{newest[3]}'
    return None


def main_runs(runs):
    """Runs of main's own events; a fork's pull request from its `main` reports that branch too."""
    return [candidate for candidate in runs if candidate['event'] in MAIN_EVENTS]


def sources_problem(conclusion, finished_at, now, changed):
    """Why the newest sources job on main does not cover HEAD, or None when it does."""
    if conclusion != 'success':
        return f'the newest sources job on main ended {conclusion}'
    if changed is None:
        return 'cannot compare that commit with HEAD'
    if now - finished_at > SOURCES_MAX_AGE:
        return f'the last sources pass is older than {SOURCES_MAX_AGE.days} days'
    touched = release_inputs(changed)
    if touched:
        return 'release inputs changed since the last sources pass: ' + ', '.join(touched)
    return None


def run(*command, check=True):
    result = subprocess.run(command, capture_output=True, text=True)
    if check and result.returncode != 0:
        raise SystemExit(f'{" ".join(command)} failed:\n{result.stderr.strip()}')
    return result.stdout.strip()


def gh_json(*command):
    return json.loads(run('gh', *command))


def parse_time(value):
    return datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))


def check_checkout(version):
    run('git', 'fetch', '--quiet', '--tags', 'origin', 'main')
    if run('git', 'rev-parse', '--abbrev-ref', 'HEAD') != 'main':
        raise SystemExit('Check out main first')
    if run('git', 'status', '--porcelain'):
        raise SystemExit('The working tree is not clean')
    head = run('git', 'rev-parse', 'HEAD')
    if head != run('git', 'rev-parse', 'origin/main'):
        raise SystemExit('HEAD is not origin/main; pull (or push) first')
    remote = run('git', 'ls-remote', '--tags', 'origin')
    for tag in (version, 'sources-' + version):
        if run('git', 'tag', '--list', tag) or f'refs/tags/{tag}' in remote.split():
            raise SystemExit(f'Tag {tag} already exists')
    return head


def check_head_ci(head):
    runs = gh_json('run', 'list', '--workflow', CI, '--branch', 'main', '--event', 'push', '--commit', head,
        '--limit', '1', '--json', 'databaseId,status,conclusion,url')
    if not runs:
        raise SystemExit('No CI run for HEAD on main yet; wait for it to start')
    ci = runs[0]
    if ci['status'] != 'completed':
        print(f'Waiting for CI on HEAD: {ci["url"]}')
        subprocess.run(['gh', 'run', 'watch', str(ci['databaseId']), '--interval', '30'], stdout=subprocess.DEVNULL)
        ci = gh_json('run', 'view', str(ci['databaseId']), '--json', 'databaseId,status,conclusion,url')
    if ci['conclusion'] != 'success':
        raise SystemExit(f'CI on HEAD did not pass ({ci["conclusion"]}): {ci["url"]}')
    return ci['url']


def check_sources(head):
    """The newest sources job that ran on main decides; a later failure outranks an older pass."""
    runs = gh_json('run', 'list', '--workflow', CI, '--branch', 'main', '--limit', '30',
        '--json', 'databaseId,event,headSha,status,url')
    for candidate in main_runs(runs):
        if candidate['status'] != 'completed':
            continue
        jobs = gh_json('run', 'view', str(candidate['databaseId']), '--json', 'jobs')['jobs']
        sources = next((job for job in jobs if job['name'] == 'sources' and job['conclusion'] != 'skipped'), None)
        if sources:
            break
    else:
        raise SystemExit('No sources job ran in the last 30 CI runs on main.\n' + SOURCES_HINT)
    finished_at = parse_time(sources['completedAt'])
    now = datetime.datetime.now(datetime.timezone.utc)
    diff = subprocess.run(['git', 'diff', '--name-only', candidate['headSha'], head], capture_output=True, text=True)
    problem = sources_problem(sources['conclusion'], finished_at, now, diff.stdout.split() if diff.returncode == 0 else None)
    if problem:
        raise SystemExit(f'Sources are not proven for HEAD: {problem} ({candidate["url"]}).\n' + SOURCES_HINT)
    age = now - finished_at
    return f'{candidate["headSha"][:7]}, {age.days}d {age.seconds // 3600}h ago: {candidate["url"]}'


def tag_and_push(version):
    pair = (version, 'sources-' + version)
    run('git', 'tag', '-s', version, '-m', f'{version} preview', 'HEAD')
    run('git', 'tag', '-s', pair[1], '-m', f'Matching sources for {version}', 'HEAD')
    for tag in pair:
        verified = subprocess.run(['git', 'tag', '-v', tag], capture_output=True, text=True)
        if verified.returncode != 0:
            run('git', 'tag', '-d', *pair)  # local only; nothing was pushed
            raise SystemExit(f'Signature check failed for {tag}; local tags removed:\n{verified.stderr.strip()}')
    run('git', 'push', '--atomic', 'origin', *(f'refs/tags/{tag}' for tag in pair))


def watch_release(version):
    for _ in range(12):
        runs = gh_json('run', 'list', '--workflow', RELEASE, '--branch', version, '--limit', '1', '--json', 'databaseId,url')
        if runs:
            break
        time.sleep(5)
    else:
        raise SystemExit(f'Tags pushed, but no {RELEASE} run appeared; check the Actions tab')
    print(f'Release run (about 45 minutes): {runs[0]["url"]}')
    watched = subprocess.run(['gh', 'run', 'watch', str(runs[0]['databaseId']), '--exit-status', '--interval', '60'],
        stdout=subprocess.DEVNULL)
    if watched.returncode != 0:
        raise SystemExit(f'Release failed: {runs[0]["url"]}\n'
            f'The tags are permanent and {version} stays incomplete; fix on main and cut the next version.')
    print(f'Released {version}: https://github.com/hman-pro/openmedia/releases/tag/{version}')


def main(argv):
    if len(argv) > 1:
        raise SystemExit('usage: cut.py [VERSION]')
    run('git', 'fetch', '--quiet', '--tags', 'origin')
    tags = run('git', 'tag', '--list', 'v*').split()
    version = argv[0] if argv else next_version(tags)
    problem = version_problem(version, tags)
    if problem:
        raise SystemExit(problem)
    head = check_checkout(version)
    ci_url = check_head_ci(head)
    sources = check_sources(head)
    print(f'\nVersion  {version} (and sources-{version})\n'
          f'Commit   {run("git", "log", "-1", "--format=%h %s")}\n'
          f'CI       {ci_url}\nSources  {sources}\n')
    if input(f'Tags are permanent. Type {version} to sign and push: ').strip() != version:
        raise SystemExit('Not confirmed; nothing was tagged')
    tag_and_push(version)
    watch_release(version)


if __name__ == '__main__':
    main(sys.argv[1:])
