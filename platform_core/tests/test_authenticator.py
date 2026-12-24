"""The authenticator app: codes, sealing, the step after a password, and the rule that a
platform administrator must have one."""

import time
from io import StringIO
from unittest import mock

from axes.utils import reset as axes_reset
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from platform_core import authenticator
from platform_core.models import AuditEvent, Authenticator, RecoveryCode, User

PASSWORD = "a long enough passphrase 42"


class CodeTests(TestCase):
    def test_codes_follow_rfc_6238(self):
        # RFC 6238 appendix B, SHA-1, T = 59 s, truncated to six digits.
        self.assertEqual(authenticator.code_at(b"12345678901234567890", 59 // 30), "287082")
        self.assertEqual(
            authenticator.code_at(b"12345678901234567890", 1111111109 // 30), "081804"
        )

    def test_a_seed_is_sealed_and_only_this_secret_key_opens_it(self):
        seed = b"x" * 20
        sealed = authenticator.seal(seed)
        self.assertNotIn("eHh4", sealed)
        self.assertEqual(authenticator.unseal(sealed), seed)
        with override_settings(SECRET_KEY="another key " * 6):
            self.assertIsNone(authenticator.unseal(sealed))
        from django.conf import settings

        with override_settings(
            SECRET_KEY="a rotated key " * 5, SECRET_KEY_FALLBACKS=[settings.SECRET_KEY]
        ):
            self.assertEqual(authenticator.unseal(sealed), seed)

    def test_the_link_names_the_issuer_and_the_key(self):
        user = User(username="ann")
        uri = authenticator.provisioning_uri(user, b"x" * 20)
        self.assertTrue(uri.startswith("otpauth://totp/Digital%20Brain%3Aann?"))
        self.assertIn("secret=" + authenticator.readable_key(b"x" * 20), uri)


@override_settings(
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class SignInTests(TestCase):
    def setUp(self):
        axes_reset()
        self.ann = User.objects.create_user("ann", password=PASSWORD)
        self.seed = authenticator.start(self.ann)
        self.codes = authenticator.confirm(self.ann, self.now())

    def now(self, offset=0):
        return authenticator.code_at(self.seed, authenticator.current_step() + offset)

    def password(self, username="ann"):
        return self.client.post(reverse("login"), {"username": username, "password": PASSWORD})

    def signed_in(self):
        return "_auth_user_id" in self.client.session

    def code(self, code):
        return self.client.post(reverse("sign-in-code"), {"code": code})

    def later(self, steps=2):
        # A code is accepted once; the next sign-in needs the next step's code.
        real = time.time
        return mock.patch(
            "platform_core.authenticator.time.time", lambda: real() + steps * 30
        )

    def test_turning_it_on_needs_a_code_from_the_app_and_gives_ten_recovery_codes(self):
        self.assertEqual(len(self.codes), 10)
        self.assertTrue(authenticator.enrolled(self.ann))
        self.assertEqual(RecoveryCode.objects.filter(user=self.ann).count(), 10)
        for code in self.codes:
            self.assertFalse(RecoveryCode.objects.filter(digest__contains=code).exists())
        self.assertTrue(AuditEvent.objects.filter(action="account.authenticator_added").exists())
        bob = User.objects.create_user("bob")
        authenticator.start(bob)
        self.assertIsNone(authenticator.confirm(bob, "000000"))
        self.assertFalse(authenticator.enrolled(bob))

    def test_a_password_alone_waits_for_the_code(self):
        response = self.password()
        self.assertRedirects(response, reverse("sign-in-code"), fetch_redirect_response=False)
        self.assertFalse(self.signed_in())
        with self.later():
            done = self.code(self.now())
        self.assertRedirects(done, "/", fetch_redirect_response=False)
        self.assertTrue(self.signed_in())
        self.assertNotIn(authenticator.PENDING_KEY, self.client.session)

    def test_a_code_is_never_accepted_twice(self):
        with self.later():
            code = self.now()
            self.password()
            self.code(code)
            self.assertTrue(self.signed_in())
            self.client.logout()
            self.password()
            again = self.code(code)
        self.assertEqual(again.status_code, 200)
        self.assertFalse(self.signed_in())

    def test_a_recovery_code_signs_in_once(self):
        self.password()
        self.code(self.codes[0].upper())
        self.assertTrue(self.signed_in())
        self.client.logout()
        self.password()
        self.code(self.codes[0])
        self.assertFalse(self.signed_in())
        self.assertEqual(authenticator.codes_left(self.ann), 9)

    def test_wrong_codes_send_the_person_back_to_the_password(self):
        self.password()
        for _ in range(authenticator.MAX_TRIES - 1):
            self.assertEqual(self.code("000000").status_code, 200)
        last = self.code("000000")
        self.assertRedirects(last, reverse("login"), fetch_redirect_response=False)
        self.assertNotIn(authenticator.PENDING_KEY, self.client.session)
        self.assertFalse(self.signed_in())

    def test_wrong_codes_count_toward_the_lockout(self):
        self.password()
        for _ in range(authenticator.MAX_TRIES):
            self.code("000000")
        self.password()
        self.code("000000")
        locked = self.code("000000")
        self.assertEqual(locked.status_code, 429)
        self.assertEqual(self.password().status_code, 429)
        self.assertFalse(self.signed_in())

    def test_the_code_page_without_a_password_is_nothing(self):
        response = self.client.get(reverse("sign-in-code"))
        self.assertRedirects(response, reverse("login"), fetch_redirect_response=False)

    def test_a_pending_password_expires(self):
        self.password()
        session = self.client.session
        session[authenticator.PENDING_KEY]["at"] -= authenticator.PENDING_SECONDS + 1
        session.save()
        with self.later():
            response = self.code(self.now())
        self.assertRedirects(response, reverse("login"), fetch_redirect_response=False)
        self.assertFalse(self.signed_in())

    def test_someone_without_an_app_signs_in_with_the_password(self):
        User.objects.create_user("bob", password=PASSWORD)
        response = self.password("bob")
        self.assertRedirects(response, "/", fetch_redirect_response=False)
        self.assertTrue(self.signed_in())

    def test_removing_it_on_their_own_screen_needs_a_code(self):
        self.client.force_login(self.ann, backend="django.contrib.auth.backends.ModelBackend")
        url = reverse("authenticator")
        self.assertContains(self.client.get(url), "10 recovery codes left")
        refused = self.client.post(url, {"action": "remove", "code": "000000"})
        self.assertEqual(refused.status_code, 200)
        self.assertTrue(authenticator.enrolled(self.ann))
        self.client.post(url, {"action": "remove", "code": self.codes[1]})
        self.assertFalse(authenticator.enrolled(self.ann))
        self.assertFalse(RecoveryCode.objects.filter(user=self.ann).exists())

    def test_setting_it_up_on_the_screen(self):
        bob = User.objects.create_user("bob")
        self.client.force_login(bob, backend="django.contrib.auth.backends.ModelBackend")
        url = reverse("authenticator")
        page = self.client.post(url, {"action": "start"})
        self.assertContains(page, "otpauth://totp/")
        seed = authenticator.pending_seed(bob)
        code = authenticator.code_at(seed, authenticator.current_step())
        done = self.client.post(url, {"action": "confirm", "code": code})
        self.assertContains(done, "Save your recovery codes")
        self.assertTrue(authenticator.enrolled(bob))
        self.assertNotContains(self.client.get(url), "otpauth://")

    def test_new_recovery_codes_replace_the_old(self):
        self.client.force_login(self.ann, backend="django.contrib.auth.backends.ModelBackend")
        self.client.post(reverse("authenticator"), {"action": "codes", "code": self.codes[0]})
        self.assertEqual(authenticator.codes_left(self.ann), 10)
        self.assertIsNone(authenticator.verify(self.ann, self.codes[1]))

    def test_a_platform_administrator_removes_it_for_a_lost_phone(self):
        admin = User.objects.create_user("root", is_platform_admin=True)
        self.client.force_login(admin, backend="django.contrib.auth.backends.ModelBackend")
        page = self.client.get(reverse("person", args=[self.ann.pk]))
        self.assertContains(page, "Remove authenticator app")
        self.client.post(reverse("person-authenticator", args=[self.ann.pk]))
        self.assertFalse(Authenticator.objects.filter(user=self.ann).exists())
        event = AuditEvent.objects.get(action="account.authenticator_removed")
        self.assertEqual(event.actor, admin)

    def test_a_platform_administrators_app_is_removed_on_the_host(self):
        admin = User.objects.create_user("root", is_platform_admin=True)
        other = User.objects.create_user("root2", is_platform_admin=True)
        authenticator.start(admin)
        authenticator.confirm(admin, authenticator.code_at(
            authenticator.pending_seed(admin), authenticator.current_step()
        ))
        self.client.force_login(other, backend="django.contrib.auth.backends.ModelBackend")
        refused = self.client.post(reverse("person-authenticator", args=[admin.pk]))
        self.assertEqual(refused.status_code, 403)
        self.assertTrue(authenticator.enrolled(admin))
        call_command("remove_authenticator", "root", stdout=StringIO())
        self.assertFalse(authenticator.enrolled(admin))

    # A platform administrator must have an app.

    def administrator(self, username="root"):
        return User.objects.create_user(username, password=PASSWORD, is_platform_admin=True)

    def add_app(self, user):
        seed = authenticator.start(user)
        return authenticator.confirm(
            user, authenticator.code_at(seed, authenticator.current_step())
        )

    def test_an_administrator_with_no_app_is_signed_in_and_held_until_one_is_added(self):
        root = self.administrator()
        response = self.password("root")
        self.assertRedirects(response, reverse("authenticator"), fetch_redirect_response=False)
        # The password still signs them in: the way in that always works.
        self.assertTrue(self.signed_in())
        for page in ("/", reverse("platform-console")):
            self.assertRedirects(
                self.client.get(page), reverse("authenticator"), fetch_redirect_response=False
            )
        self.assertEqual(self.client.get(reverse("logo")).status_code, 200)
        url = reverse("authenticator")
        with override_settings(DEMONSTRATION_ALLOWED=False):
            self.assertContains(self.client.get(url), "this is the only page you can open")
        self.client.post(url, {"action": "start"})
        code = authenticator.code_at(authenticator.pending_seed(root), authenticator.current_step())
        self.assertContains(self.client.post(url, {"action": "confirm", "code": code}),
                            "Save your recovery codes")
        self.assertNotIn(authenticator.REQUIRED_KEY, self.client.session)
        self.assertEqual(self.client.get(reverse("platform-console")).status_code, 200)

    def test_an_enrolment_left_half_way_is_taken_up_again_and_nothing_is_on(self):
        root = self.administrator()
        url = reverse("authenticator")
        self.password("root")
        before = self.client.get(url)
        # What is needed is said before anything is asked for.
        for said in ("Have these ready", "Your phone", "ten recovery codes", "Step 1 of 3"):
            self.assertContains(before, said)
        self.client.post(url, {"action": "start"})
        self.assertContains(self.client.get(url), "Step 2 of 3")
        wrong = self.client.post(url, {"action": "confirm", "code": "000000"})
        self.assertContains(wrong, "Nothing has been changed.")
        self.assertFalse(authenticator.enrolled(root))
        # The browser is closed there, and the person comes back another day.
        self.client.logout()
        self.assertRedirects(self.password("root"), url, fetch_redirect_response=False)
        again = self.client.get(url)
        self.assertEqual(again.status_code, 200)
        self.assertContains(again, "Step 2 of 3")
        self.client.post(url, {"action": "cancel"})
        self.assertContains(self.client.get(url), "Step 1 of 3")
        self.assertFalse(authenticator.enrolled(root))
        self.assertRedirects(self.client.get("/"), url, fetch_redirect_response=False)

    def test_a_demonstration_lets_an_administrator_set_it_up_later(self):
        root = self.administrator()
        url = reverse("authenticator")
        console = reverse("platform-console")
        self.client.post(f"{reverse('login')}?next={console}",
                         {"username": "root", "password": PASSWORD, "next": console})
        self.assertRedirects(self.client.get("/"), url, fetch_redirect_response=False)
        self.assertContains(self.client.get(url), "Set up later")
        # Half way through setting it up is no trap either.
        self.assertContains(self.client.post(url, {"action": "start"}), "Set up later")
        # On to the page that was asked for, and every other opens too.
        self.assertRedirects(self.client.post(url, {"action": "later"}), console)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertFalse(authenticator.enrolled(root))
        event = AuditEvent.objects.get(action="account.authenticator_put_off")
        self.assertEqual(event.actor, root)
        # The page still offers to add one, and has nothing left to put off.
        self.client.post(url, {"action": "cancel"})
        later = self.client.get(url)
        self.assertContains(later, "Add an authenticator app")
        self.assertNotContains(later, "Set up later")
        # For this session only: the next sign-in asks again.
        self.client.logout()
        self.assertRedirects(self.password("root"), url, fetch_redirect_response=False)
        self.assertRedirects(self.client.get("/"), url, fetch_redirect_response=False)

    def test_a_session_held_before_the_choice_existed_can_take_it(self):
        self.administrator()
        self.password("root")
        session = self.client.session
        session[authenticator.REQUIRED_KEY] = True
        session.save()
        self.assertRedirects(
            self.client.post(reverse("authenticator"), {"action": "later"}),
            "/", fetch_redirect_response=False,
        )

    @override_settings(DEMONSTRATION_ALLOWED=False)
    def test_a_real_deployment_offers_no_later_and_refuses_one(self):
        self.administrator()
        self.password("root")
        url = reverse("authenticator")
        self.assertNotContains(self.client.get(url), "Set up later")
        self.client.post(url, {"action": "later"})
        self.assertRedirects(self.client.get("/"), url, fetch_redirect_response=False)
        self.assertFalse(
            AuditEvent.objects.filter(action="account.authenticator_put_off").exists()
        )

    def test_a_held_administrator_can_still_sign_out(self):
        self.administrator()
        self.password("root")
        self.client.post(reverse("logout"))
        self.assertFalse(self.signed_in())

    def test_an_administrator_with_an_app_is_asked_for_its_code_like_anyone(self):
        self.add_app(self.administrator())
        response = self.password("root")
        self.assertRedirects(response, reverse("sign-in-code"), fetch_redirect_response=False)
        self.assertFalse(self.signed_in())

    def test_an_administrator_cannot_remove_their_own_app(self):
        root = self.administrator()
        codes = self.add_app(root)
        self.client.force_login(root, backend="django.contrib.auth.backends.ModelBackend")
        url = reverse("authenticator")
        self.assertNotContains(self.client.get(url), "Remove the app")
        self.client.post(url, {"action": "remove", "code": codes[0]})
        self.assertTrue(authenticator.enrolled(root))

    def test_a_session_is_released_once_its_person_is_no_longer_an_administrator(self):
        root = self.administrator()
        self.password("root")
        User.objects.filter(pk=root.pk).update(is_platform_admin=False)
        self.assertNotEqual(self.client.get("/").get("Location"), reverse("authenticator"))
        self.assertNotIn(authenticator.REQUIRED_KEY, self.client.session)
