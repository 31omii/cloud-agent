import hashlib
import secrets
from datetime import timedelta

from allauth.account.models import EmailAddress
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from .models import Invite, Membership, Organization, Role


def access(user, org_id, *, admin=False, lock=False):
    # Scope the lookup before reading team data. Return 404 to unrelated users.
    teams = Organization.objects.filter(membership__user=user)
    if lock:
        teams = teams.select_for_update()
    org = get_object_or_404(teams, pk=org_id)
    membership = get_object_or_404(Membership, user=user, organization=org)
    if admin and membership.role != Role.ADMIN:
        raise PermissionDenied
    return org, membership.role == Role.ADMIN


@transaction.atomic
def create_team(user, form):
    org = form.save()
    Membership.objects.create(organization=org, user=user, role=Role.ADMIN)
    return org


@transaction.atomic
def change_member(user, org_id, member_id, role):
    org, _ = access(user, org_id, admin=True, lock=True)
    member = get_object_or_404(org.membership_set, pk=member_id)
    if role not in (*Role.values, "REMOVE"):
        raise ValidationError("Unknown role.")
    if member.role == Role.ADMIN and role != Role.ADMIN:
        if not org.membership_set.filter(role=Role.ADMIN).exclude(pk=member.pk).exists():
            raise ValidationError("Promote another administrator first.")
    if role == "REMOVE":
        member.delete()
    else:
        member.role = role
        member.save(update_fields=["role"])


def digest(code):
    return hashlib.sha256(code.encode()).hexdigest()


def issue_invite(org, role, email):
    code = secrets.token_urlsafe(32)
    Invite.objects.create(
        organization=org,
        role=role,
        email=email.lower(),
        token_digest=digest(code),
        expires_at=timezone.now() + timedelta(days=7),
    )
    return code


@transaction.atomic
def accept_invite(user, code):
    now = timezone.now()
    invite = (
        Invite.objects.select_for_update()
        .filter(token_digest=digest(code), expires_at__gt=now, accepted_at=None)
        .first()
    )
    if invite is None:
        raise ValidationError("That invitation is invalid, expired or already used.")
    if (
        invite.email
        and not EmailAddress.objects.filter(
            user=user, email__iexact=invite.email, verified=True
        ).exists()
    ):
        raise ValidationError("Sign in with the verified email on the invitation.")
    if Membership.objects.filter(organization=invite.organization, user=user).exists():
        raise ValidationError("You already belong to this team.")
    claimed = Invite.objects.filter(pk=invite.pk, accepted_at=None, expires_at__gt=now).update(
        accepted_at=now
    )
    if claimed != 1:
        raise ValidationError("This invitation is no longer available.")
    Membership.objects.create(user=user, organization=invite.organization, role=invite.role)
    return invite.organization
