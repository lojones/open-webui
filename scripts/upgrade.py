#!/usr/bin/env python3

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path


FORK_URL = 'https://github.com/lojones/open-webui.git'
UPSTREAM_URL = 'https://github.com/open-webui/open-webui.git'
GITHUB_REPOSITORY = 'lojones/open-webui'

DEV_BRANCH = 'lojoai-customization'
MAIN_BRANCH = 'main'

PR_TITLE_PREFIX = 'Upgrade Open WebUI to '

# The repository this script lives in.
DEFAULT_DIRECTORY = Path(__file__).resolve().parents[1]


def run(command, cwd=None, capture=False, check=True):
    """Run a command and display it first."""
    print(f'\n$ {" ".join(command)}')

    result = subprocess.run(
        command,
        cwd=cwd,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
        check=False,
    )

    if check and result.returncode != 0:
        if capture:
            if result.stdout:
                print(result.stdout, file=sys.stderr)
            if result.stderr:
                print(result.stderr, file=sys.stderr)

        raise subprocess.CalledProcessError(
            result.returncode,
            command,
            output=result.stdout,
            stderr=result.stderr,
        )

    return result


def require_command(command):
    if shutil.which(command) is None:
        raise RuntimeError(f"Required command '{command}' was not found in PATH.")


def normalize_tag(version):
    """Normalize a numeric version to the upstream v-prefixed tag name."""
    numeric_version = version[1:] if version.startswith('v') else version

    if not re.fullmatch(r'\d+(?:\.\d+)+', numeric_version):
        raise argparse.ArgumentTypeError('version must be numeric (for example, 0.10.2 or v0.10.2)')

    return f'v{numeric_version}'


def ensure_git_identity(repo):
    name = run(
        ['git', 'config', 'user.name'],
        cwd=repo,
        capture=True,
        check=False,
    ).stdout.strip()

    email = run(
        ['git', 'config', 'user.email'],
        cwd=repo,
        capture=True,
        check=False,
    ).stdout.strip()

    if not name or not email:
        raise RuntimeError(
            'Git user.name and user.email must be configured.\n\n'
            'Run:\n'
            '  git config --global user.name "Your Name"\n'
            '  git config --global user.email "your-email@example.com"'
        )


def prepare_repository(target):
    """
    Clone the fork into target, or update it if target is already a clone
    of the repository.
    """
    if not target.exists():
        run(['git', 'clone', '--no-tags', FORK_URL, str(target)])
    elif not (target / '.git').is_dir():
        if any(target.iterdir()):
            raise RuntimeError(f'{target} exists but is not a Git repository.')

        run(['git', 'clone', '--no-tags', FORK_URL, str(target)])
    else:
        print(f'\nUsing existing repository: {target}')

    origin_url = run(
        ['git', 'remote', 'get-url', 'origin'],
        cwd=target,
        capture=True,
    ).stdout.strip()

    print(f'Origin remote: {origin_url}')

    # Make sure origin uses HTTPS and points to the user's fork.
    run(
        ['git', 'remote', 'set-url', 'origin', FORK_URL],
        cwd=target,
    )

    upstream_exists = (
        run(
            ['git', 'remote', 'get-url', 'upstream'],
            cwd=target,
            capture=True,
            check=False,
        ).returncode
        == 0
    )

    if upstream_exists:
        run(
            ['git', 'remote', 'set-url', 'upstream', UPSTREAM_URL],
            cwd=target,
        )
    else:
        run(
            ['git', 'remote', 'add', 'upstream', UPSTREAM_URL],
            cwd=target,
        )

    run(['git', 'fetch', '--no-tags', 'origin', '--prune'], cwd=target)


def ref_exists(repo, ref):
    return (
        run(
            ['git', 'show-ref', '--verify', '--quiet', ref],
            cwd=repo,
            check=False,
        ).returncode
        == 0
    )


def is_ancestor(repo, ancestor, descendant):
    result = run(
        ['git', 'merge-base', '--is-ancestor', ancestor, descendant],
        cwd=repo,
        check=False,
    )

    # 0 means yes and 1 means no; anything else is a real error.
    if result.returncode not in (0, 1):
        raise RuntimeError(f'Could not compare {ancestor} with {descendant}.')

    return result.returncode == 0


def ensure_clean_worktree(repo):
    """Stop if a merge is unfinished or tracked files have changes."""
    merge_in_progress = (
        run(
            ['git', 'rev-parse', '--verify', '--quiet', 'MERGE_HEAD'],
            cwd=repo,
            capture=True,
            check=False,
        ).returncode
        == 0
    )

    if merge_in_progress:
        raise RuntimeError(
            f'A merge is still in progress in {repo}.\n'
            "Finish it with 'git commit', or abandon it with "
            "'git merge --abort', then run this script again."
        )

    changes = run(
        ['git', 'status', '--porcelain', '--untracked-files=no'],
        cwd=repo,
        capture=True,
    ).stdout.rstrip()

    if changes:
        raise RuntimeError(
            f'{repo} has uncommitted changes:\n{changes}\n\nCommit or stash them, then run this script again.'
        )


def fetch_tag(repo, tag):
    """Fetch the upstream tag into FETCH_HEAD and return its commit."""
    print(f'\nSelected upstream tag: {tag}')

    # Fetch only the requested tag. FETCH_HEAD avoids modifying or colliding
    # with any existing local tag that has the same name.
    run(
        [
            'git',
            'fetch',
            '--no-tags',
            'upstream',
            f'refs/tags/{tag}',
        ],
        cwd=repo,
    )

    return run(
        ['git', 'rev-parse', 'FETCH_HEAD^{commit}'],
        cwd=repo,
        capture=True,
    ).stdout.strip()


def checkout_dev_branch(repo, tag, tag_commit):
    """
    Check out the development branch, matching the fork's copy.

    Unpushed local commits are never discarded. They are kept when they
    already contain the requested tag (an earlier --no-push run or a resolved
    conflict); otherwise the script stops.
    """
    if ref_exists(repo, f'refs/remotes/origin/{DEV_BRANCH}'):
        base = f'origin/{DEV_BRANCH}'
    else:
        base = f'origin/{MAIN_BRANCH}'
        print(f'\norigin/{DEV_BRANCH} does not exist; creating it from {base}.')

    local_ref = f'refs/heads/{DEV_BRANCH}'

    if ref_exists(repo, local_ref):
        unpushed = run(
            ['git', 'log', '--oneline', '--first-parent', f'{base}..{local_ref}'],
            cwd=repo,
            capture=True,
        ).stdout.rstrip()

        if unpushed:
            if is_ancestor(repo, base, local_ref) and is_ancestor(repo, tag_commit, local_ref):
                print(f'\n{DEV_BRANCH} already contains {tag}. Continuing with these unpushed commits:\n{unpushed}')
                run(['git', 'checkout', DEV_BRANCH], cwd=repo)
                return

            raise RuntimeError(
                f'{DEV_BRANCH} has commits that are not on {base}:\n'
                f'{unpushed}\n\n'
                'Push them, or move them to another branch, then run this '
                'script again.'
            )

    run(['git', 'checkout', '-B', DEV_BRANCH, base], cwd=repo)


def merge_tag(repo, tag):
    """Merge the tag that fetch_tag left in FETCH_HEAD."""
    try:
        run(
            [
                'git',
                'merge',
                '--no-edit',
                'FETCH_HEAD',
            ],
            cwd=repo,
        )
    except subprocess.CalledProcessError:
        conflicts = run(
            ['git', 'diff', '--name-only', '--diff-filter=U'],
            cwd=repo,
            capture=True,
            check=False,
        ).stdout.rstrip()

        if conflicts:
            print(
                f'\nThe merge has conflicts in:\n{conflicts}\n\n'
                f'Repository: {repo}\n\n'
                'Resolve the conflicts and then run:\n'
                '  git add <resolved-files>\n'
                f'  git commit -m "Merge upstream {tag}"\n\n'
                'Then run this script again to push and open the pull '
                'request.\n\n'
                'To abandon the merge instead, run:\n'
                '  git merge --abort',
                file=sys.stderr,
            )
        else:
            print(
                f"\nThe merge failed, but not because of conflicts. See Git's message above.\nRepository: {repo}",
                file=sys.stderr,
            )
        raise


def push_dev_branch(repo):
    run(
        ['git', 'push', '-u', 'origin', DEV_BRANCH],
        cwd=repo,
    )


def create_or_find_pull_request(repo, tag):
    title = f'{PR_TITLE_PREFIX}{tag}'
    body = f'Upgrades the customized Open WebUI branch to the selected upstream tag: `{tag}`.\n\nSource: {UPSTREAM_URL}'

    # Check whether an open PR already exists.
    existing = run(
        [
            'gh',
            'pr',
            'list',
            '--repo',
            GITHUB_REPOSITORY,
            '--head',
            DEV_BRANCH,
            '--base',
            MAIN_BRANCH,
            '--state',
            'open',
            '--json',
            'url,title',
            '--jq',
            '.[0] // empty | [.url, .title] | @tsv',
        ],
        cwd=repo,
        capture=True,
    ).stdout.strip()

    if existing:
        url, existing_title = existing.split('\t', 1)
        print(f'\nAn open pull request already exists:\n{url}')

        # Only rewrite titles this script generated, never a custom one.
        if existing_title != title and existing_title.startswith(PR_TITLE_PREFIX):
            run(
                ['gh', 'pr', 'edit', url, '--title', title, '--body', body],
                cwd=repo,
            )
        return

    # Refresh origin/main before checking whether there is anything to merge.
    run(
        ['git', 'fetch', '--no-tags', 'origin', MAIN_BRANCH],
        cwd=repo,
    )

    commit_count_result = run(
        [
            'git',
            'rev-list',
            '--count',
            f'origin/{MAIN_BRANCH}..origin/{DEV_BRANCH}',
        ],
        cwd=repo,
        capture=True,
    )

    commit_count = int(commit_count_result.stdout.strip())

    if commit_count == 0:
        print(f'\nNo commits differ between {DEV_BRANCH} and {MAIN_BRANCH}. A pull request is not needed.')
        return

    result = run(
        [
            'gh',
            'pr',
            'create',
            '--repo',
            GITHUB_REPOSITORY,
            '--head',
            DEV_BRANCH,
            '--base',
            MAIN_BRANCH,
            '--title',
            title,
            '--body',
            body,
        ],
        cwd=repo,
        capture=True,
    )

    print(f'\nPull request created:\n{result.stdout.strip()}')


def main():
    parser = argparse.ArgumentParser(
        description=('Upgrade lojones/open-webui from a selected upstream tag and open a pull request.')
    )
    parser.add_argument(
        'version',
        type=normalize_tag,
        help='upstream version to merge (for example, 0.10.2 or v0.10.2)',
    )
    parser.add_argument(
        '--directory',
        default=DEFAULT_DIRECTORY,
        help='Repository to upgrade, cloned if missing (default: this repository)',
    )
    parser.add_argument(
        '--no-pr',
        action='store_true',
        help='Push the development branch without creating a pull request',
    )
    parser.add_argument(
        '--no-push',
        action='store_true',
        help=('Merge locally and stop, so the result can be checked; run again without this option to push it'),
    )
    args = parser.parse_args()

    tag = args.version
    target = Path(args.directory).expanduser().resolve()

    require_command('git')
    require_command('gh')

    # Confirm GitHub CLI authentication and configure Git to use its
    # HTTPS credentials.
    run(['gh', 'auth', 'status'])
    run(['gh', 'auth', 'setup-git'])

    prepare_repository(target)
    ensure_git_identity(target)

    ensure_clean_worktree(target)
    tag_commit = fetch_tag(target, tag)
    checkout_dev_branch(target, tag, tag_commit)
    merge_tag(target, tag)

    if args.no_push:
        print(f'\n{tag} is merged locally in {target}. Nothing was pushed.')
        print('Check the result, then run again without --no-push.')
        return

    push_dev_branch(target)

    if not args.no_pr:
        create_or_find_pull_request(target, tag)

    print('\nUpgrade process completed successfully.')
    print(f'Upstream version: {tag}')
    print(f'Development branch: {DEV_BRANCH}')


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        print(f'\nERROR: {exc}', file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print('\nCancelled.', file=sys.stderr)
        sys.exit(130)
