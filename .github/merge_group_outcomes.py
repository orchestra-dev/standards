import json
import os
import re
import subprocess
from pathlib import Path


def output(*command: str) -> str:
    return subprocess.check_output(command, text=True)


def queue_parents(base: str, head: str) -> tuple[str, ...]:
    """Find the pull request head added by each queue merge, in queue order."""
    for revision in (base, head):
        if not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise ValueError("the merge group has an invalid revision")

    parent = head
    heads = []
    for line in output(
        "git", "rev-list", "--first-parent", "--parents", f"{base}..{head}"
    ).splitlines():
        fields = line.split()
        if len(fields) != 3 or fields[0] != parent:
            raise ValueError(
                "the merge group does not have one pull request parent per merge"
            )
        _, parent, pr_head = fields
        heads.append(pr_head)
    if parent != base or not heads:
        raise ValueError("the merge group does not have a merge path to its base")
    return tuple(reversed(heads))


def queued_pull_requests() -> tuple[int, ...]:
    group = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())["merge_group"]
    if (
        group["base_ref"] != "refs/heads/main"
        or group["head_sha"] != os.environ["GITHUB_SHA"]
    ):
        raise ValueError("the merge group does not match this verification")
    if output("git", "rev-parse", "HEAD").strip() != group["head_sha"]:
        raise ValueError("the checkout does not match the merge group")

    heads = queue_parents(group["base_sha"], group["head_sha"])
    repository = os.environ["GITHUB_REPOSITORY"]
    pages = json.loads(
        output(
            "gh",
            "api",
            "--paginate",
            "--slurp",
            f"repos/{repository}/pulls?state=open&base=main&per_page=100",
        )
    )
    numbers = []
    for head in heads:
        matches = [
            pr["number"] for page in pages for pr in page if pr["head"]["sha"] == head
        ]
        if len(matches) != 1:
            raise ValueError(
                "a merge parent does not identify a unique open pull request"
            )
        numbers.extend(matches)
    return tuple(numbers)


def main() -> None:
    try:
        numbers = queued_pull_requests()
    except (KeyError, ValueError, subprocess.CalledProcessError):
        print(
            "::warning::Could not resolve the merge group pull requests. Verifying with main outcomes."
        )
        scope = "main"
    else:
        scope = "merge/" + ",".join(map(str, numbers))
    with open(os.environ["GITHUB_OUTPUT"], "a") as result:
        result.write(f"scope={scope}\n")


if __name__ == "__main__":
    main()
