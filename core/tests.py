from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Application, Client, Review, ReviewComment, ReviewReaction, User, Work


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="seasonship@gmail.com",
)
class ApplicationDecisionTests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            username="client@example.com",
            email="client@example.com",
            password="testpass123",
            role=User.Role.CLIENT,
        )
        self.company = Client.objects.create(user=self.client_user, name="Acme")
        self.participant = User.objects.create_user(
            username="participant@example.com",
            email="participant@example.com",
            password="testpass123",
            role=User.Role.PARTICIPANT,
        )
        self.work = Work.objects.create(
            client=self.company,
            title="Backend Intern",
            company_name="Acme",
        )
        self.application = Application.objects.create(
            user=self.participant,
            work=self.work,
            status=Application.Status.ACCEPTED,
        )

    def test_accepted_application_cannot_be_changed(self):
        self.client.force_login(self.client_user)

        response = self.client.post(
            reverse(
                "update_application_status",
                kwargs={
                    "application_id": self.application.id,
                    "status": Application.Status.REJECTED,
                },
            )
        )

        self.assertRedirects(
            response,
            reverse("internship_applicants", kwargs={"work_id": self.work.id}),
        )
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, Application.Status.ACCEPTED)

    def test_decision_sends_email_to_participant(self):
        self.application.status = Application.Status.PENDING
        self.application.save(update_fields=["status"])
        self.client.force_login(self.client_user)

        response = self.client.post(
            reverse(
                "update_application_status",
                kwargs={
                    "application_id": self.application.id,
                    "status": Application.Status.REJECTED,
                },
            )
        )

        self.assertRedirects(
            response,
            reverse("internship_applicants", kwargs={"work_id": self.work.id}),
        )
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.participant.email])
        self.assertIn("Backend Intern", mail.outbox[0].subject)
        self.assertIn("rejected", mail.outbox[0].body.lower())


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="seasonship@gmail.com",
)
class ApplicationNotificationTests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            username="notifyclient@example.com",
            email="notifyclient@example.com",
            password="testpass123",
            role=User.Role.CLIENT,
        )
        self.company = Client.objects.create(user=self.client_user, name="Nova Labs")
        self.participant = User.objects.create_user(
            username="notifyparticipant@example.com",
            email="notifyparticipant@example.com",
            password="testpass123",
            role=User.Role.PARTICIPANT,
            first_name="Asha",
            last_name="Patel",
        )
        self.work = Work.objects.create(
            client=self.company,
            title="Data Intern",
            company_name="Nova Labs",
            status=Work.Status.OPEN,
        )

    def test_apply_sends_email_to_client(self):
        self.client.force_login(self.participant)

        response = self.client.post(
            reverse("apply_internship", kwargs={"work_id": self.work.id})
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            Application.objects.filter(user=self.participant, work=self.work).exists()
        )
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.client_user.email])
        self.assertIn("Data Intern", mail.outbox[0].subject)
        self.assertIn("Asha Patel applied", mail.outbox[0].body)


class ReviewInteractionTests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            username="company@example.com",
            email="company@example.com",
            password="testpass123",
            role=User.Role.CLIENT,
        )
        self.company = Client.objects.create(user=self.client_user, name="Orbit Labs")
        self.author = User.objects.create_user(
            username="author@example.com",
            email="author@example.com",
            password="testpass123",
            role=User.Role.PARTICIPANT,
            first_name="Review",
            last_name="Author",
        )
        self.other_participant = User.objects.create_user(
            username="other@example.com",
            email="other@example.com",
            password="testpass123",
            role=User.Role.PARTICIPANT,
        )
        self.work = Work.objects.create(
            client=self.company,
            title="Frontend Intern",
            company_name="Orbit Labs",
        )
        self.review = Review.objects.create(
            work=self.work,
            reviewer=self.author,
            rating=4,
            comment="Helpful mentorship and good project scope.",
        )

    def test_review_author_cannot_like_own_review(self):
        self.client.force_login(self.author)

        response = self.client.post(
            reverse(
                "submit_review_reaction",
                kwargs={"review_id": self.review.id, "reaction_type": ReviewReaction.Value.LIKE},
            )
        )

        self.assertRedirects(response, reverse("reviews"))
        self.assertFalse(ReviewReaction.objects.filter(review=self.review, user=self.author).exists())

    def test_other_participant_can_react_and_comment(self):
        self.client.force_login(self.other_participant)

        react_response = self.client.post(
            reverse(
                "submit_review_reaction",
                kwargs={"review_id": self.review.id, "reaction_type": ReviewReaction.Value.LIKE},
            )
        )
        comment_response = self.client.post(
            reverse("submit_review_comment", kwargs={"review_id": self.review.id}),
            {"comment": "Thanks for sharing this, super useful."},
        )

        self.assertRedirects(react_response, reverse("reviews"))
        self.assertRedirects(comment_response, reverse("reviews"))
        self.assertTrue(
            ReviewReaction.objects.filter(
                review=self.review,
                user=self.other_participant,
                value=ReviewReaction.Value.LIKE,
            ).exists()
        )
        self.assertTrue(
            ReviewComment.objects.filter(
                review=self.review,
                user=self.other_participant,
                comment="Thanks for sharing this, super useful.",
            ).exists()
        )
