"""Offline tests for CCC label authority, including pushes after relabeling."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/ccc"))
import authorize_pr as auth  # noqa: E402

AUTHOR = {"type": "User", "login": "author", "id": 1}
LABELER = {"type": "User", "login": "labeler", "id": 2}


def event(actor, action="labeled", name=auth.LABEL):
    return {"event": action, "label": {"name": name}, "actor": actor}


def test_latest_application_wins_across_pages():
    pages = [[event(AUTHOR)], [event(AUTHOR, "unlabeled")]]
    assert auth.last_labeler(pages) is None
    pages.append([event(LABELER), event(AUTHOR, name="release"), {"event": "commented"}])
    assert auth.last_labeler(pages) == LABELER
    pages.append([event(None)])
    assert auth.last_labeler(pages) is None


@pytest.mark.parametrize("permission", ["admin", "maintain", "write", "triage", "read", "none"])
def test_only_admin_qualifies_without_membership(monkeypatch, permission):
    lookup = Mock(
        side_effect=[
            {"permission": permission, "user": AUTHOR},
            subprocess.CalledProcessError(1, "gh"),
        ]
    )
    monkeypatch.setattr(auth, "api", lookup)
    assert auth.eligible(AUTHOR) is (permission == "admin")


def test_public_member_and_bots(monkeypatch):
    lookup = Mock(side_effect=[{"permission": "write"}, None])
    monkeypatch.setattr(auth, "api", lookup)
    assert auth.eligible(AUTHOR)
    lookup.assert_called_with("orgs/Comfy-Org/public_members/author")
    assert not auth.eligible(dict(AUTHOR, type="Bot"))
    assert not auth.eligible(None)


@pytest.mark.parametrize("denied", ["author", "labeler", None])
def test_requires_both_people_on_every_run(monkeypatch, denied):
    pr = {
        "state": "open",
        "base": {"ref": "main"},
        "user": AUTHOR,
        "head": {"repo": {"full_name": auth.REPO}, "sha": "head", "ref": "branch"},
        "labels": [{"name": auth.LABEL}],
    }
    pages = [[event(AUTHOR)], [event(AUTHOR, "unlabeled"), event(LABELER)]]
    monkeypatch.setattr(auth, "api", Mock(side_effect=[pr, pages]))
    monkeypatch.setattr(auth, "approved", lambda *_: True)
    monkeypatch.setattr(auth, "eligible", lambda user: user["login"] != denied)
    if denied:
        with pytest.raises(SystemExit, match=denied):
            auth.authorize(1, "head", "branch")
    else:
        assert auth.authorize(1, "head", "branch")


@pytest.mark.parametrize(
    "pr_changes,review_changes,allowed",
    [
        ({}, {}, True),
        ({"isDraft": True}, {}, False),
        ({"headRefOid": "next"}, {}, False),
        ({"reviewDecision": "REVIEW_REQUIRED"}, {}, False),
        ({"reviewDecision": "CHANGES_REQUESTED"}, {}, False),
        ({"reviewDecision": None}, {}, False),
        ({"latestOpinionatedReviews": {"nodes": []}}, {}, False),
        ({}, {"commit": {"oid": "old"}}, False),
        ({}, {"state": "DISMISSED"}, False),
        ({}, {"state": "COMMENTED"}, False),
        ({}, {"author": {"__typename": "Bot", "login": "bot"}}, False),
        ({}, {"author": {"__typename": "User", "login": "Author"}}, False),
        ({}, {"authorCanPushToRepository": False}, False),
        ({}, {"author": None}, False),
    ],
)
def test_approval_gate(monkeypatch, pr_changes, review_changes, allowed):
    review = {
        "state": "APPROVED",
        "author": {"__typename": "User", "login": "reviewer"},
        "commit": {"oid": "head"},
        "authorCanPushToRepository": True,
        **review_changes,
    }
    pr = {
        "headRefOid": "head",
        "isDraft": False,
        "reviewDecision": "APPROVED",
        "latestOpinionatedReviews": {"nodes": [review]},
        **pr_changes,
    }
    response = auth.json.dumps({"data": {"repository": {"pullRequest": pr}}})
    monkeypatch.setattr(subprocess, "check_output", Mock(return_value=response))
    assert auth.approved(42, "head", "author") is allowed


def test_label_without_approval_cannot_authorize(monkeypatch):
    pr = {
        "state": "open",
        "base": {"ref": "main"},
        "user": AUTHOR,
        "head": {"repo": {"full_name": auth.REPO}, "sha": "head", "ref": "branch"},
        "labels": [{"name": auth.LABEL}],
    }
    monkeypatch.setattr(auth, "api", Mock(side_effect=[pr, [[event(LABELER)]]]))
    monkeypatch.setattr(auth, "eligible", lambda _: True)
    monkeypatch.setattr(auth, "approved", lambda *_: False)
    assert not auth.authorize(1, "head", "branch")


@pytest.mark.parametrize(
    "author_id,labeler_id,actor_id,trigger,decision,draft,head,allowed",
    [
        (192523189, 192523189, "192523189", "comfyui-wiki", "REVIEW_REQUIRED", False, "head", True),
        (1, 192523189, "192523189", "comfyui-wiki", "REVIEW_REQUIRED", False, "head", False),
        (192523189, 2, "192523189", "comfyui-wiki", "REVIEW_REQUIRED", False, "head", False),
        (192523189, 192523189, "3", "comfyui-wiki", "REVIEW_REQUIRED", False, "head", False),
        (192523189, 192523189, "192523189", "other", "REVIEW_REQUIRED", False, "head", False),
        (
            192523189,
            192523189,
            "192523189",
            "comfyui-wiki",
            "CHANGES_REQUESTED",
            False,
            "head",
            False,
        ),
        (192523189, 192523189, "192523189", "comfyui-wiki", "REVIEW_REQUIRED", True, "head", False),
        (
            192523189,
            192523189,
            "192523189",
            "comfyui-wiki",
            "REVIEW_REQUIRED",
            False,
            "next",
            False,
        ),
    ],
)
def test_personal_exception(
    monkeypatch, author_id, labeler_id, actor_id, trigger, decision, draft, head, allowed
):
    owner = {"login": "comfyui-wiki", "type": "User", "id": author_id}
    pr = {
        "state": "open",
        "base": {"ref": "main"},
        "user": owner,
        "head": {"repo": {"full_name": auth.REPO}, "sha": "head", "ref": "branch"},
        "labels": [{"name": auth.LABEL}],
    }
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request_target")
    monkeypatch.setenv("GITHUB_ACTOR_ID", actor_id)
    monkeypatch.setenv("GITHUB_TRIGGERING_ACTOR", trigger)
    pages = [[event(dict(owner, id=labeler_id))]]
    monkeypatch.setattr(auth, "api", Mock(side_effect=[pr, pages]))
    monkeypatch.setattr(auth, "eligible", lambda _: True)
    review = {"headRefOid": head, "isDraft": draft, "reviewDecision": decision}
    response = auth.json.dumps({"data": {"repository": {"pullRequest": review}}})
    monkeypatch.setattr(subprocess, "check_output", Mock(return_value=response))
    assert auth.authorize(1, "head", "branch") is allowed


def test_draft_workflow_uses_one_personal_secret_only_after_authorization():
    workflow = Path(__file__).resolve().parents[2] / ".github/workflows/ccc-drafts.yml"
    checks, sync = workflow.read_text().split("- name: Sync draft records")
    assert "persist-credentials: false" in checks
    assert "secrets." not in checks
    writer, writeback = sync.split("- name: Commit verified mappings")
    assert "GH_TOKEN" not in writer
    assert '--force-with-lease="refs/heads/$BRANCH:$HEAD_SHA"' in writeback
    assert "steps.final_guard.outputs.run == 'true'" in sync
    assert sync.count("secrets.") == 2
    for name in ("CCC_API_KEY", "COMFY_CLOUD_API_KEY"):
        assert name + ": ${{ secrets.LIN_COMFY_API_KEY }}" in sync
