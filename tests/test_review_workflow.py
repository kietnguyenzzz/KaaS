import pytest

from kaytiee.core.errors import InvalidTransitionError
from kaytiee.models.common import Market, Platform
from kaytiee.models.content import ContentProject
from kaytiee.models.review import ALLOWED_TRANSITIONS, Actor, ActorKind, ReviewStatus

S = ReviewStatus
HUMAN = Actor(kind=ActorKind.HUMAN, name="operator")
SYSTEM = Actor(kind=ActorKind.SYSTEM, name="pipeline")


def make_project(status: ReviewStatus = S.DRAFT) -> ContentProject:
    return ContentProject(
        title="Test", market=Market.VN, platforms=[Platform.TIKTOK], status=status
    )


def test_happy_path_to_published():
    p = make_project()
    p.transition_to(S.RESEARCHING, SYSTEM)
    p.transition_to(S.PROCESSING, SYSTEM)
    p.transition_to(S.READY_FOR_REVIEW, SYSTEM)
    p.transition_to(S.APPROVED, HUMAN, "looks good")
    assert p.is_approved_for_publishing
    p.transition_to(S.PUBLISHED, HUMAN)
    assert p.status is S.PUBLISHED
    assert [e.to_status for e in p.history] == [
        S.RESEARCHING,
        S.PROCESSING,
        S.READY_FOR_REVIEW,
        S.APPROVED,
        S.PUBLISHED,
    ]


@pytest.mark.parametrize("start", [s for s in S if s is not S.APPROVED])
def test_publishing_requires_approved_state(start):
    with pytest.raises(InvalidTransitionError):
        make_project(start).transition_to(S.PUBLISHED, HUMAN)


@pytest.mark.parametrize("target", [S.APPROVED, S.CHANGES_REQUESTED])
def test_system_cannot_make_review_decisions(target):
    p = make_project(S.READY_FOR_REVIEW)
    with pytest.raises(InvalidTransitionError):
        p.transition_to(target, SYSTEM, "auto")
    assert p.status is S.READY_FOR_REVIEW
    assert p.history == []


def test_system_cannot_publish():
    with pytest.raises(InvalidTransitionError):
        make_project(S.APPROVED).transition_to(S.PUBLISHED, SYSTEM)


def test_changes_requested_needs_note_and_returns_to_work():
    p = make_project(S.READY_FOR_REVIEW)
    with pytest.raises(InvalidTransitionError):
        p.transition_to(S.CHANGES_REQUESTED, HUMAN)
    p.transition_to(S.CHANGES_REQUESTED, HUMAN, "hook too long")
    p.transition_to(S.PROCESSING, SYSTEM)
    assert p.status is S.PROCESSING


def test_failed_can_retry():
    p = make_project(S.PROCESSING)
    p.transition_to(S.FAILED, SYSTEM, "ffmpeg error")
    p.transition_to(S.PROCESSING, SYSTEM)
    assert p.status is S.PROCESSING


def test_published_is_terminal():
    assert ALLOWED_TRANSITIONS[S.PUBLISHED] == frozenset()


def test_every_status_has_transition_entry():
    assert set(ALLOWED_TRANSITIONS) == set(S)


def test_cannot_skip_review():
    with pytest.raises(InvalidTransitionError):
        make_project(S.PROCESSING).transition_to(S.APPROVED, HUMAN)
