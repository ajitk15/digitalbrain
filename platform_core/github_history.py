"""What a GitHub repository's merged pull requests changed, for ground-truth replays.

Read-only, and only through `github_write.call` and `github_write.read_file` - so
through `fetching`, address-checked and pinned, against the hardcoded GitHub API
host; no second fetcher. Nothing here writes to GitHub, clones, or runs anything.

`merged_pulls` lists closed pull requests a page at a time (`MAX_PAGES` at most)
and keeps those GitHub says were merged; `keys_in` finds the ticket keys a pull
request names in its title, branch or body; `pull_files` lists what it changed
(`/pulls/{n}/files`, paged, with each file's patch); `case_files` reads each
changed file at the pull request's base and at its merge commit. A pull request
GitHub has no merge commit for is not a change that landed, and is skipped.

`replay_mine` turns what this reads into cases of `benchmarks/replay-*.json`
(`replay_pack`). The Jira import is never asked where a fix is: it carries no
pull request link, and putting one into `connector_kinds.header` would supersede
every imported record.
"""

import re
from urllib.parse import quote

from django.core.exceptions import ValidationError

from .github_write import API, call, read_file

#: Pages of closed pull requests read at most, `PER_PAGE` a page: a bounded read
#: of a repository's recent history, never its whole past.
MAX_PAGES = 10
PER_PAGE = 100
#: Pages of one pull request's files: GitHub lists at most 3,000, 100 a page.
MAX_FILE_PAGES = 5
#: A case reads at most this many files at each of two refs.
MAX_CASE_FILES = 20


def merged_pulls(repository, token, pages=MAX_PAGES):
    """(merged pull requests newest-updated first, whether the read reached the end)."""
    from .code_graph_ingest import valid_name

    valid_name(repository)
    found, complete = [], False
    for page in range(1, max(1, min(pages, MAX_PAGES)) + 1):
        batch = call(
            f"{API}/repos/{repository}/pulls?state=closed&sort=updated&direction=desc"
            f"&per_page={PER_PAGE}&page={page}",
            token,
            label="GitHub",
        )
        if not isinstance(batch, list):
            raise ValidationError("GitHub answered the pull request list with something else.")
        found.extend(pull for pull in batch if isinstance(pull, dict) and pull.get("merged_at"))
        if len(batch) < PER_PAGE:
            complete = True
            break
    return found, complete


def keys_in(pull, pattern):
    """The ticket keys `pattern` matches in a pull request's title, branch or body,
    in the order first named."""
    compiled = re.compile(pattern)
    head = pull.get("head") or {}
    seen = []
    for text in (pull.get("title"), head.get("ref"), pull.get("body")):
        for match in compiled.finditer(str(text or "")):
            key = match.group(0)
            if key not in seen:
                seen.append(key)
    return seen


def pull_files(repository, number, token):
    """[{path, previous, status, patch}] of one pull request's changed files."""
    files = []
    for page in range(1, MAX_FILE_PAGES + 1):
        batch = call(
            f"{API}/repos/{repository}/pulls/{int(number)}/files?per_page={PER_PAGE}&page={page}",
            token,
            label="GitHub",
        )
        if not isinstance(batch, list):
            raise ValidationError("GitHub answered the file list with something else.")
        for item in batch:
            if not isinstance(item, dict) or not item.get("filename"):
                continue
            files.append({
                "path": item["filename"],
                "previous": item.get("previous_filename") or item["filename"],
                "status": item.get("status") or "modified",
                "patch": item.get("patch") or "",
            })
        if len(batch) < PER_PAGE:
            break
    return files


def refs(pull):
    """(base sha, merge commit sha) of a merged pull request, or a refusal."""
    base = ((pull.get("base") or {}).get("sha")) or ""
    merged = pull.get("merge_commit_sha") or ""
    if not re.fullmatch(r"[0-9a-f]{7,64}", base) or not re.fullmatch(r"[0-9a-f]{7,64}", merged):
        raise ValidationError(
            f"Pull request {pull.get('number')} has no base and merge commit to read."
        )
    return base, merged


def case_files(repository, pull, token, wanted=None):
    """({path: {"before", "after"}}, base sha, fix sha): each changed file `wanted`
    accepts (all by default) as it read at the base and at the merge commit. An
    added file has no before and a removed one no after; a file GitHub will not
    return as text (binary, too large) is left out."""
    base, merged = refs(pull)
    files = {}
    for item in pull_files(repository, pull["number"], token):
        if wanted is not None and not wanted(item["path"]):
            continue
        if len(files) >= MAX_CASE_FILES:
            break
        before = None if item["status"] == "added" else read_file(
            repository, item["previous"], quote(base), token
        )
        after = None if item["status"] == "removed" else read_file(
            repository, item["path"], quote(merged), token
        )
        if before is None and after is None:
            continue
        files[item["path"]] = {
            "before": before["text"] if before else None,
            "after": after["text"] if after else None,
        }
    return files, base, merged
