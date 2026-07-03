from django.db import models
from django.contrib.auth.models import AbstractUser
from pathlib import Path

class User(AbstractUser):
    class Role(models.TextChoices):
        PARTICIPANT = "participant", "Participant"
        CLIENT = "client", "Client"
        ADMIN = "admin", "Admin"

    # AbstractUser already has: id (auto PK), username, email, password, is_active, date_joined, etc.
    # You asked for: role, is_active, created_at

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.PARTICIPANT,
    )

    # If you want email unique like your SQL:
    email = models.EmailField(unique=True, blank=True, null=True)

    # Separate created_at (you can also just use date_joined)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.username


class Client(models.Model):
    class ClientType(models.TextChoices):
        COMPANY = "company", "Company"
        STARTUP = "startup", "Startup"
        AGENCY = "agency", "Agency"
        LAB = "lab", "Lab"
        INDIVIDUAL = "individual", "Individual"

    # clients.user_id INT NOT NULL UNIQUE, FK users(id)
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="client_profile",
    )
    name = models.CharField(max_length=255)
    client_type = models.CharField(
        max_length=20,
        choices=ClientType.choices,
        default=ClientType.COMPANY,
    )
    logo_url = models.URLField(blank=True, null=True)
    description = models.TextField(blank=True, null=True)
    location = models.CharField(max_length=255, blank=True, null=True)
    website = models.CharField(max_length=255, blank=True, null=True)

    @property
    def is_company_type(self):
        return self.client_type == self.ClientType.COMPANY

    def __str__(self):
        return self.name


class ParticipantProfile(models.Model):
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="participant_profile",
    )
    headline = models.CharField(max_length=255, blank=True, null=True)
    bio = models.TextField(blank=True, null=True)
    skills = models.TextField(blank=True, null=True)
    institution = models.CharField(max_length=255, blank=True, null=True)
    graduation_year = models.CharField(max_length=50, blank=True, null=True)
    resume_file = models.FileField(upload_to="resumes/", blank=True, null=True)

    @property
    def skills_list(self):
        if not self.skills:
            return []
        return [skill.strip() for skill in self.skills.split(",") if skill.strip()]

    @property
    def resume_is_image(self):
        if not self.resume_file:
            return False
        return Path(self.resume_file.name).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif"}

    def __str__(self):
        return f"ParticipantProfile({self.user.username})"


class Work(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"

    # works.client_id INT NOT NULL FK clients(id)
    client = models.ForeignKey(
        Client,
        on_delete=models.CASCADE,
        related_name="works",
    )

    title = models.CharField(max_length=255)
    company_name = models.CharField(max_length=255, blank=True, null=True)
    description = models.TextField(blank=True, null=True)
    season = models.CharField(max_length=100, blank=True, null=True)  # e.g. 'Summer 2026'
    requirements = models.TextField(blank=True, null=True)  # courses/skills/qualifications
    location = models.CharField(max_length=255, blank=True, null=True)
    start_date = models.DateField(blank=True, null=True)
    duration = models.CharField(max_length=100, blank=True, null=True)
    openings = models.PositiveIntegerField(blank=True, null=True)
    stipend = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
    )

    deadline = models.DateField(blank=True, null=True)
    skills = models.CharField(max_length=255, blank=True, null=True)

    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.OPEN,
    )

    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def display_company_name(self):
        if self.client_id and self.client.user.role == User.Role.CLIENT and self.client.name:
            return self.client.name
        if self.company_name:
            return self.company_name
        if self.client_id and self.client.name:
            return self.client.name
        if self.client_id and self.client.user_id:
            return self.client.user.get_full_name() or self.client.user.username
        return "Unknown Company"

    @property
    def display_logo_url(self):
        if self.client_id and self.client.logo_url:
            return self.client.logo_url
        return ""

    def __str__(self):
        return f"{self.title} ({self.display_company_name})"


class Review(models.Model):
    # reviews.work_id INT NOT NULL
    work = models.ForeignKey(
        Work,
        on_delete=models.CASCADE,
        related_name="reviews",
    )
    # reviews.reviewer_id INT NOT NULL (user/participant)
    reviewer = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="reviews",
    )
    rating = models.PositiveSmallIntegerField()  # 1-5
    comment = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["work"]),
        ]

    def __str__(self):
        return f"Review {self.rating}/5 on {self.work.title}"


class ReviewReaction(models.Model):
    class Value(models.TextChoices):
        LIKE = "like", "Like"
        DISLIKE = "dislike", "Dislike"

    review = models.ForeignKey(
        Review,
        on_delete=models.CASCADE,
        related_name="reactions",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="review_reactions",
    )
    value = models.CharField(
        max_length=10,
        choices=Value.choices,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = (("review", "user"),)
        indexes = [
            models.Index(fields=["review", "value"]),
        ]

    def __str__(self):
        return f"{self.user.username} {self.value}d review {self.review_id}"


class ReviewComment(models.Model):
    review = models.ForeignKey(
        Review,
        on_delete=models.CASCADE,
        related_name="comments",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="review_comments",
    )
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        related_name="replies",
        blank=True,
        null=True,
    )
    comment = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["review", "created_at"]),
        ]

    def __str__(self):
        return f"Comment by {self.user.username} on review {self.review_id}"


class Portfolio(models.Model):
    # portfolio.user_id INT NOT NULL
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="portfolio_items",
    )
    # work_id can be NULL for external work
    work = models.ForeignKey(
        Work,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="portfolio_items",
    )
    title = models.CharField(max_length=255)
    role = models.CharField(max_length=255, blank=True, null=True)
    description = models.TextField(blank=True, null=True)
    tech_stack = models.CharField(max_length=255, blank=True, null=True)
    project_url = models.URLField(blank=True, null=True)
    attachment = models.FileField(upload_to="portfolio_projects/", blank=True, null=True)
    self_rating = models.PositiveSmallIntegerField()  # 1-5
    completion_date = models.DateField(blank=True, null=True)

    @property
    def tech_stack_list(self):
        if not self.tech_stack:
            return []
        return [item.strip() for item in self.tech_stack.split(",") if item.strip()]

    @property
    def attachment_is_image(self):
        if not self.attachment:
            return False
        return Path(self.attachment.name).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif"}

    class Meta:
        indexes = [
            models.Index(fields=["user"]),
        ]

    def __str__(self):
        return f"{self.title} ({self.user.username})"


class Bookmark(models.Model):
    # bookmarks.user_id INT NOT NULL
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="bookmarks",
    )
    # bookmarks.work_id INT NOT NULL
    work = models.ForeignKey(
        Work,
        on_delete=models.CASCADE,
        related_name="bookmarked_by",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = (("user", "work"),)  # UNIQUE (user_id, work_id)
        # or in new Django versions you can use UniqueConstraint in constraints

    def __str__(self):
        return f"{self.user.username} -> {self.work.title}"


class Application(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"

    # applications.user_id INT NOT NULL (participant)
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="applications",
    )
    # applications.work_id INT NOT NULL
    work = models.ForeignKey(
        Work,
        on_delete=models.CASCADE,
        related_name="applications",
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
    )
    applied_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = (("user", "work"),)

    def __str__(self):
        return f"{self.user.username} applied to {self.work.title}"


class Activity(models.Model):
    class Type(models.TextChoices):
        APPLICATION = "application", "Application"
        REVIEW = "review", "Review"
        PROFILE = "profile", "Profile Update"
        SAVED = "saved", "Saved Job"
        OTHER = "other", "Other"

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="activities",
    )
    activity_type = models.CharField(
        max_length=20,
        choices=Type.choices,
        default=Type.OTHER,
    )
    message = models.CharField(max_length=255)
    link = models.CharField(max_length=255, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.username}: {self.message}"
