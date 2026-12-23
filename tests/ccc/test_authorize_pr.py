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
    monkeypatch.delenv("CCC_ORG_READ_TOKEN", raising=False)
    lookup = Mock(
        side_effect=[
            {"permission": permission, "user": AUTHOR},
            subprocess.CalledProcessError(1, "gh"),
        ]
    )
    monkeypatch.setattr(auth, "api", lookup)
    assert auth.eligible(AUTHOR) is (permission == "admin")


@pytest.mark.parametrize("state", ["active", "pending"])
def test_private_membership(monkeypatch, state):
    monkeypatch.setenv("CCC_ORG_READ_TOKEN", "org-read")
    lookup = Mock(
        side_effect=[
            {"permission": "write"},
            {"state": state, "user": AUTHOR},
            subprocess.CalledProcessError(1, "gh"),
        ]
    )
    monkeypatch.setattr(auth, "api", lookup)
    assert auth.eligible(AUTHOR) is (state == "active")
    assert lookup.call_args_list[1].kwargs == {"org_token": "org-read"}


def test_public_member_and_bots(monkeypatch):
    monkeypatch.delenv("CCC_ORG_READ_TOKEN", raising=False)
    lookup = Mock(side_effect=[{"permission": "write"}, None])
    monkeypatch.setattr(auth, "api", lookup)
    assert auth.eligible(AUTHOR)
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
    monkeypatch.setattr(auth, "eligible", lambda user: user["login"] != denied)
    if denied:
        with pytest.raises(SystemExit, match=denied):
            auth.authorize(1, "head", "branch")
    else:
        assert auth.authorize(1, "head", "branch")
