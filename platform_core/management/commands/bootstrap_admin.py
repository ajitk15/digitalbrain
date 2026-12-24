from getpass import getpass

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from platform_core.models import AuditEvent, User

#: Two passwords that differ, or one too easy to guess, are asked for again here: a person
#: setting up a computer should not have to start over for a slip of the finger.
TRIES = 3


class Command(BaseCommand):
    help = "Create the initial platform administrator using an interactive password prompt."

    def handle(self, *args, **options):
        username = settings.SITE_ADMIN_USER_ID
        if not username:
            raise CommandError("Set SITE_ADMIN_USER_ID in .env (only this key is allowed).")
        if User.objects.filter(is_platform_admin=True).exists():
            raise CommandError("Platform administrator already exists; bootstrap is disabled.")
        if User.objects.filter(username=username).exists():
            raise CommandError("User ID already exists. Bootstrap cannot elevate existing users.")
        user = User(username=username, is_platform_admin=True)
        try:
            user.full_clean(exclude=["password", "last_login"])
        except ValidationError as error:
            raise CommandError("; ".join(error.messages)) from None
        user.set_password(self.password(user))
        with transaction.atomic():
            # Asked again: somebody may have made one while this waited for a password.
            if User.objects.filter(is_platform_admin=True).exists():
                raise CommandError("Platform administrator already exists; bootstrap is disabled.")
            user.save()
            AuditEvent.objects.create(
                actor=user, action="platform.admin_bootstrapped", resource_id=str(user.pk)
            )
        self.stdout.write(self.style.SUCCESS("Platform administrator created."))

    def password(self, user):
        """One that was typed twice alike and passes the rules, asked for up to `TRIES` times.

        What to choose, and why it is asked for again, are part of the question: getpass
        writes to the window itself, and a line printed beside it arrives out of turn when
        a launcher is reading what this prints."""
        said = (
            "Choose a password of 14 characters or more; a few words together work well. "
            "Nothing shows while you type."
        )
        for left in range(TRIES - 1, -1, -1):
            password = getpass(f"{said}\r\nNew administrator password (14+ characters): ")
            if password != getpass("Confirm password: "):
                said = "Passwords do not match."
            else:
                try:
                    validate_password(password, user)
                except ValidationError as error:
                    said = " ".join(error.messages)
                else:
                    return password
            if not left:
                raise CommandError(said)
            said = f"{said} Try again."
