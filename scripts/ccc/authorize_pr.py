"""Authorize a labeled CCC run against current GitHub data, using only base-branch code."""

import json
import os
import subprocess
from urllib.parse import quote

REPO = "Comfy-Org/workflow_templates"
ORG = REPO.split("/")[0]
LABEL = "sync-to-ccc"

# Only waives the CCC draft review requirement. Never read this identity from PR data.
REVIEW_EXCEPTION_ID = 192523189  # comfyui-wiki


def personal_review_exception(author, labeler):
    """The same account must own, label and trigger the PR, including re-runs."""
    return (
        author.get("id") == REVIEW_EXCEPTION_ID
        and labeler.get("id") == REVIEW_EXCEPTION_ID
        and os.environ.get("GITHUB_EVENT_NAME") == "pull_request_target"
        and os.environ.get("GITHUB_ACTOR_ID") == str(REVIEW_EXCEPTION_ID)
        and os.environ.get("GITHUB_TRIGGERING_ACTOR", "").casefold() == "comfyui-wiki"
    )


def api(path, *, paginate=False, org_token=None):
    """Use the organization credential only for a membership lookup."""
    command = ["gh", "api", path]
    if paginate:
        command.extend(["--paginate", "--slurp"])
    env = os.environ.copy()
    env.pop("CCC_ORG_READ_TOKEN", None)
    if org_token:
        env["GH_TOKEN"] = org_token
    result = subprocess.run(command, env=env, capture_output=True, text=True, check=True)
    return json.loads(result.stdout) if result.stdout.strip() else None


def eligible(user):
    if not user or user.get("type") != "User" or not user.get("login") or not user.get("id"):
        return False
    login = quote(user["login"], safe="")
    try:
        access = api(f"repos/{REPO}/collaborators/{login}/permission")
        if access.get("permission") == "admin" and access["user"]["id"] == user["id"]:
            return True
    except subprocess.CalledProcessError:
        # A member without repository access can still qualify through the organization.
        pass
    token = os.environ.get("CCC_ORG_READ_TOKEN")
    if token:
        try:
            membership = api(f"orgs/{ORG}/memberships/{login}", org_token=token)
            if membership.get("state") == "active" and membership["user"]["id"] == user["id"]:
                return True
        except subprocess.CalledProcessError:
            pass
    try:
        # GitHub returns 204 for a public member and 404 otherwise.
        return api(f"orgs/{ORG}/public_members/{login}") is None
    except subprocess.CalledProcessError:
        return False


def last_labeler(pages):
    for page in reversed(pages):
        for event in reversed(page):
            if event.get("event") not in ("labeled", "unlabeled"):
                continue
            if (event.get("label") or {}).get("name") != LABEL:
                continue
            return event.get("actor") if event["event"] == "labeled" else None
    return None


REVIEW_QUERY = """
query($number: Int!) {
  repository(owner: "Comfy-Org", name: "workflow_templates") {
    pullRequest(number: $number) {
      headRefOid isDraft reviewDecision
      latestOpinionatedReviews(first: 100) {
        nodes { state author { __typename login } authorCanPushToRepository commit { oid } }
      }
    }
  }
}
"""


def approved(number, sha, author, exception=False):
    """GitHub can retain an approval across pushes. Require one for the actual head."""
    env = os.environ.copy()
    env.pop("CCC_ORG_READ_TOKEN", None)
    raw = subprocess.check_output(
        ["gh", "api", "graphql", "-f", f"query={REVIEW_QUERY}", "-F", f"number={number}"],
        env=env,
        text=True,
    )
    pr = json.loads(raw)["data"]["repository"]["pullRequest"]
    if pr["isDraft"] or pr["headRefOid"] != sha:
        return False
    if exception and pr["reviewDecision"] in ("REVIEW_REQUIRED", "APPROVED"):
        print("Using comfyui-wiki's personal CCC draft review exception.")
        return True
    if pr["reviewDecision"] != "APPROVED":
        return False
    for review in pr["latestOpinionatedReviews"]["nodes"]:
        reviewer = review.get("author") or {}
        if (
            review["state"] == "APPROVED"
            and (review.get("commit") or {}).get("oid") == sha
            and review["authorCanPushToRepository"]
            and reviewer.get("__typename") == "User"
            and reviewer.get("login", "").casefold() not in ("", author.casefold())
        ):
            return True
    return False


def authorize(number, sha, branch):
    pr = api(f"repos/{REPO}/pulls/{number}")
    if not (
        pr["state"] == "open"
        and pr["base"]["ref"] == "main"
        and (pr["head"]["repo"] or {}).get("full_name") == REPO
        and pr["head"]["sha"] == sha
        and pr["head"]["ref"] == branch
        and any(label["name"] == LABEL for label in pr["labels"])
    ):
        print("Queued PR is stale, closed, external or no longer labeled.")
        return False

    # synchronize/reopened senders are not necessarily the person who applied the label.
    pages = api(f"repos/{REPO}/issues/{number}/timeline?per_page=100", paginate=True)
    actor = last_labeler(pages)
    for role, user in (("PR author", pr["user"]), ("labeler", actor)):
        if not eligible(user):
            raise SystemExit(
                f"CCC denied: cannot verify {role} as repository admin or active {ORG} member. "
                "For private membership, configure CCC_ORG_READ_TOKEN with Members read access."
            )
    exception = personal_review_exception(pr["user"], actor)
    if not approved(number, sha, pr["user"]["login"], exception):
        print("CCC waiting for a human approval of the current PR head.")
        return False
    return True


if __name__ == "__main__":
    if authorize(int(os.environ["PR"]), os.environ["HEAD_SHA"], os.environ["BRANCH"]):
        with open(os.environ["GITHUB_OUTPUT"], "a") as handle:
            print("run=true", file=handle)
