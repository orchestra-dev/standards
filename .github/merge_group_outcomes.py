import json
import os
import re
import subprocess
from pathlib import Path


def output(*command: str) -> str:
    return subprocess.check_output(command, text=True)


def first_parent_path(base: str, head: str) -> tuple[tuple[str, ...], ...]:
    for revision in (base, head):
        if not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise ValueError("expected full commit identifiers")

    parent = head
    commits = []
    for line in output(
        "git", "rev-list", "--first-parent", "--parents", f"{base}..{head}"
    ).splitlines():
        fields = tuple(line.split())
        if len(fields) not in (2, 3) or fields[0] != parent:
            raise ValueError("the checkout does not contain the first-parent path")
        commits.append(fields)
        parent = fields[1]
    if parent != base or not commits:
        raise ValueError("the checkout does not contain a path to the event base")
    return tuple(reversed(commits))


def queue_parents(base: str, head: str) -> tuple[str, ...]:
    """Find the pull request head added by each queue merge, in queue order."""
    commits = first_parent_path(base, head)
    if any(len(commit) != 3 for commit in commits):
        raise ValueError("the merge group has a commit without a pull request parent")
    return tuple(commit[2] for commit in commits)


def pull_requests(endpoint: str) -> list:
    pages = json.loads(output("gh", "api", "--paginate", "--slurp", endpoint))
    return [pr for page in pages for pr in page]


def opened(repository: str) -> list:
    return pull_requests(f"repos/{repository}/pulls?state=open&base=main&per_page=100")


def queued_pull_requests(group: dict, *, repository: str) -> tuple[int, ...]:
    if group["base_ref"] != "refs/heads/main":
        raise ValueError("the merge group does not target main")
    heads = queue_parents(group["base_sha"], group["head_sha"])
    requests = opened(repository)
    numbers = []
    for head in heads:
        matches = [pr["number"] for pr in requests if pr["head"]["sha"] == head]
        if len(matches) != 1:
            raise ValueError("a merge parent does not identify a unique open pull request")
        numbers.extend(matches)
    return tuple(numbers)


def associated(repository: str, *, revision: str) -> list[int]:
    requests = pull_requests(f"repos/{repository}/commits/{revision}/pulls?per_page=100")
    return [
        pr["number"]
        for pr in requests
        if pr["merge_commit_sha"] == revision and pr["base"]["ref"] == "main"
    ]


def pushed_pull_requests(event: dict, *, repository: str) -> tuple[int, ...]:
    if event["ref"] != "refs/heads/main":
        raise ValueError("the push does not target main")
    commits = first_parent_path(event["before"], event["after"])
    pending = None
    numbers = []
    for revision, _, *merged in commits:
        try:
            matches = associated(repository, revision=revision)
        except subprocess.CalledProcessError:
            if not merged:
                raise
            matches = []
        if not matches and merged:
            # The push may arrive before GitHub updates the pull request metadata.
            if pending is None:
                pending = opened(repository)
            (head,) = merged
            matches = [pr["number"] for pr in pending if pr["head"]["sha"] == head]
        if len(matches) > 1:
            raise ValueError("a pushed commit identifies more than one pull request")
        numbers.extend(matches)
    return tuple(dict.fromkeys(numbers))


def matching_checkout(revision: str) -> bool:
    return (
        revision == os.environ["GITHUB_SHA"]
        and output("git", "rev-parse", "HEAD").strip() == revision
    )


def resolve() -> tuple[int, ...]:
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    repository = os.environ["GITHUB_REPOSITORY"]
    match os.environ.get("GITHUB_EVENT_NAME", "merge_group"):
        case "merge_group" if matching_checkout(event["merge_group"]["head_sha"]):
            return queued_pull_requests(event["merge_group"], repository=repository)
        case "push" if matching_checkout(event["after"]):
            return pushed_pull_requests(event, repository=repository)
        case _:
            raise ValueError("the checkout does not match the verification event")


def main() -> None:
    try:
        numbers = resolve()
    except (KeyError, TypeError, ValueError, subprocess.CalledProcessError):
        print(
            "::warning::Could not resolve the pull requests for this revision. Verifying with main outcomes."
        )
        numbers = ()
    scope = "merge/" + ",".join(map(str, numbers)) if numbers else "main"
    with open(os.environ["GITHUB_OUTPUT"], "a") as result:
        result.write(f"scope={scope}\n")


if __name__ == "__main__":
    main()
