from django.contrib.auth import authenticate, login, logout
from django.contrib.auth import update_session_auth_hash
from django.shortcuts import render, redirect
from django.urls import reverse
from urllib.parse import urlencode
from django.contrib.auth.decorators import login_required
from django.db import models
from django.db import connection
from django.db.models import Count, Prefetch, Q
from django.utils import timezone
from django.core.mail import send_mail
from django.conf import settings
from django.contrib import messages
from django import forms

from .models import (
    User,
    Work,
    Review,
    ReviewComment,
    ReviewReaction,
    Client,
    Application,
    Activity,
    ParticipantProfile,
    Portfolio,
    Bookmark,
)  # custom models


def _is_client_user(user):
    return user.role == User.Role.CLIENT and hasattr(user, "client_profile")


def _is_participant_user(user):
    return user.role == User.Role.PARTICIPANT


def _safe_redirect_target(request, fallback_url):
    next_url = request.POST.get("next") or request.GET.get("next") or request.META.get("HTTP_REFERER")
    if next_url and next_url.startswith("/"):
        return next_url
    return fallback_url


def _review_interactions_ready():
    existing_tables = set(connection.introspection.table_names())
    return {"core_reviewreaction", "core_reviewcomment"}.issubset(existing_tables)


def _send_notification_email(subject, message, recipient_email):
    if not recipient_email:
        return False
    try:
        send_mail(
            subject=subject,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[recipient_email],
            fail_silently=False,
        )
        return True
    except Exception:
        return False


def _participant_applied_to_work(user, work):
    return (
        _is_participant_user(user)
        and Application.objects.filter(user=user, work=work).exists()
    )


def _can_comment_on_review(user, review):
    if _is_participant_user(user):
        return True
    return _is_client_user(user) and review.work.client.user_id == user.id


def _build_review_interaction_state(review, user, interactions_enabled):
    review.user_reaction = None
    review.likes_count = getattr(review, "likes_count", 0)
    review.dislikes_count = getattr(review, "dislikes_count", 0)
    review.comments_count = getattr(review, "comments_count", 0)
    review.comments_list = list(review.comments.all()) if interactions_enabled else []
    newest_comments = sorted(
        review.comments_list,
        key=lambda item: item.created_at,
        reverse=True,
    ) if interactions_enabled else []
    review.preview_comments = newest_comments[:2] if interactions_enabled else []
    review.remaining_comments = max(len(review.comments_list) - len(review.preview_comments), 0)
    review.can_react = interactions_enabled and _is_participant_user(user)
    review.can_comment = interactions_enabled and (
        _is_participant_user(user)
        or (_is_client_user(user) and review.work.client.user_id == user.id)
    )
    if interactions_enabled and _is_participant_user(user):
        for reaction in review.reactions.all():
            if reaction.user_id == user.id:
                review.user_reaction = reaction.value
                break
    return review


def _build_review_comment_threads(review):
    comments = list(review.comments_list)
    by_parent = {}
    for comment in comments:
        comment.replies_list = []
        by_parent.setdefault(comment.parent_id, []).append(comment)

    for parent_id, child_comments in by_parent.items():
        child_comments.sort(key=lambda item: item.created_at)
        if parent_id is None:
            continue
        for comment in comments:
            if comment.id == parent_id:
                comment.replies_list = child_comments
                break

    review.thread_comments = by_parent.get(None, [])
    return review


def login_view(request):
    print("VIEW REACHED, METHOD =", request.method)

    if request.method == "POST":
        print("POST DATA =", request.POST.dict())

        email = request.POST.get("email", "").strip().lower()
        password = request.POST.get("password", "")

        print("email:", email, "password:", "*" * len(password))

        if not email or not password:
            print("=> missing email/password, rendering login.html again")
            return render(
                request,
                "login.html",
                {"form_error": "Email and password are required."},
            )

        print("=> LOGIN branch")

        try:
            user_obj = User.objects.get(email=email)
        except User.DoesNotExist:
            user_obj = None

        if user_obj is not None:
            user = authenticate(
                request,
                username=user_obj.username,  # Django auth uses username internally
                password=password,
            )
        else:
            user = None

        print("authenticate() returned:", user)

        if user is not None:
            login(request, user)
            print("=> login success, redirecting home")
            return redirect("home")
        else:
            print("=> invalid credentials, rendering login.html again")
            return render(
                request,
                "login.html",
                {"form_error": "Invalid email or password."},
            )

    print("=> GET request, just rendering login.html")
    return render(request, "login.html")


def signup_view(request):
    requested_account_type = request.GET.get("account_type", "").strip()
    locked_account_type = User.Role.CLIENT if requested_account_type == User.Role.CLIENT else ""

    if request.method == "POST":
        name = request.POST.get("name", "").strip()
        phone = request.POST.get("phone", "").strip()
        email = request.POST.get("email", "").strip().lower()
        password = request.POST.get("password", "")
        confirm_password = request.POST.get("confirm_password", "")
        account_type = request.POST.get("account_type", locked_account_type or User.Role.PARTICIPANT)
        public_name = request.POST.get("public_name", "").strip()
        client_type = request.POST.get("client_type", Client.ClientType.COMPANY)
        website = request.POST.get("website", "").strip()
        location = request.POST.get("location", "").strip()
        description = request.POST.get("description", "").strip()
        logo_url = request.POST.get("logo_url", "").strip()

        if not name or not phone or not email or not password or not confirm_password:
            return render(
                request,
                "signup.html",
                {"form_error": "All fields are required.", "selected_account_type": account_type, "locked_account_type": locked_account_type},
            )

        if password != confirm_password:
            return render(
                request,
                "signup.html",
                {"form_error": "Passwords do not match.", "selected_account_type": account_type, "locked_account_type": locked_account_type},
            )

        if User.objects.filter(email=email).exists():
            return render(
                request,
                "signup.html",
                {"form_error": "Account already exists. Try signing in instead.", "selected_account_type": account_type, "locked_account_type": locked_account_type},
            )

        if account_type not in {User.Role.PARTICIPANT, User.Role.CLIENT}:
            return render(
                request,
                "signup.html",
                {"form_error": "Please choose a valid account type.", "selected_account_type": account_type, "locked_account_type": locked_account_type},
            )

        if account_type == User.Role.CLIENT and not public_name:
            return render(
                request,
                "signup.html",
                {"form_error": "Client accounts need a public organization name.", "selected_account_type": account_type, "locked_account_type": locked_account_type},
            )

        user = User.objects.create_user(
            username=email,
            email=email,
            password=password,
            first_name=name.split()[0] if name else "",
            last_name=" ".join(name.split()[1:]) if len(name.split()) > 1 else "",
            role=account_type,
        )

        if account_type == User.Role.CLIENT:
            Client.objects.create(
                user=user,
                name=public_name,
                client_type=client_type if client_type in Client.ClientType.values else Client.ClientType.COMPANY,
                website=website or None,
                location=location or None,
                description=description or None,
                logo_url=logo_url or None,
            )

        subject = "Welcome to SeasonShip!"
        message = (
            f"Hi {name},\n\nYour account has been created successfully.\n\n"
            f"Email: {email}\nPhone: {phone}\n\nThank you for joining!"
        )
        from_email = settings.DEFAULT_FROM_EMAIL
        recipient_list = [email]
        send_mail(subject, message, from_email, recipient_list)

        login(request, user)
        return redirect("home")

    return render(
        request,
        "signup.html",
        {
            "selected_account_type": locked_account_type or User.Role.PARTICIPANT,
            "locked_account_type": locked_account_type,
        },
    )


@login_required
def home_view(request):
    user_name = request.user.get_full_name() or request.user.username

    if _is_client_user(request.user):
        applications_count = Application.objects.filter(work__client=request.user.client_profile).count()
        saved_count = request.user.client_profile.works.count()
        portfolio_count = Application.objects.filter(
            work__client=request.user.client_profile,
            status=Application.Status.PENDING,
        ).count()
        stats_labels = {
            "applications": "Received Applications",
            "saved": "Internships Posted",
            "portfolio": "Pending Decisions",
        }
    else:
        applications_count = request.user.applications.count()
        saved_count = request.user.bookmarks.count()
        portfolio_count = request.user.portfolio_items.count()
        stats_labels = {
            "applications": "Applications",
            "saved": "Saved Jobs",
            "portfolio": "Portfolio Items",
        }

    # Recent activity (latest 5)
    recent_activity = list(request.user.activities.all()[:5])

    # Featured internships (latest open)
    featured_internships = Work.objects.filter(status=Work.Status.OPEN).order_by("-created_at")[:3]

    context = {
        "user_name": user_name,
        "applications_count": applications_count,
        "saved_count": saved_count,
        "portfolio_count": portfolio_count,
        "stats_labels": stats_labels,
        "recent_activity": recent_activity,
        "featured_internships": featured_internships,
    }

    return render(request, "home.html", context)


@login_required
def internships_view(request):
    if request.method == "POST":
        if not _is_client_user(request.user):
            messages.error(request, "Only client accounts can post internships.")
            return redirect("internships")

        title = request.POST.get("title")
        location = request.POST.get("location")
        description = request.POST.get("description")
        requirements = request.POST.get("requirements")
        start_date_str = request.POST.get("start_date")
        duration = request.POST.get("duration")
        openings_str = request.POST.get("openings")
        stipend_str = request.POST.get("stipend")
        deadline_str = request.POST.get("deadline")
        skills = request.POST.get("skills")

        # Parse start date
        start_date = None
        if start_date_str:
            try:
                start_date = timezone.datetime.strptime(start_date_str, '%Y-%m-%d').date()
            except ValueError:
                start_date = None

        # Parse stipend
        stipend = None
        if stipend_str:
            try:
                stipend = float(stipend_str)
            except ValueError:
                stipend = None

        openings = None
        if openings_str:
            try:
                openings = int(openings_str)
                if openings < 1:
                    openings = None
            except ValueError:
                openings = None

        # Parse deadline
        deadline = None
        if deadline_str:
            try:
                deadline = timezone.datetime.strptime(deadline_str, '%Y-%m-%d').date()
            except ValueError:
                deadline = None

        client = request.user.client_profile

        Work.objects.create(
            title=title,
            client=client,
            company_name=client.name,
            description=description,
            location=location,
            requirements=requirements,
            start_date=start_date,
            duration=duration,
            openings=openings,
            stipend=stipend,
            deadline=deadline,
            skills=skills,
            status=Work.Status.OPEN,
        )
        messages.success(request, "Internship posted successfully!")
        return redirect("internships")

    # GET parameters
    q = request.GET.get('q', '').strip()
    sort = request.GET.get('sort', 'date')
    category = request.GET.get('category', '').strip()
    location_filter = request.GET.get('location', '').strip()
    duration_filter = request.GET.get('duration', '').strip()
    stipend_min_str = request.GET.get('stipend_min', '').strip()
    view_mode = request.GET.get('view', 'grid')
    show_post = request.GET.get('show_post') == '1'
    can_post_internships = _is_client_user(request.user)

    # Base queryset: open internships, not expired
    internships = Work.objects.filter(
        status=Work.Status.OPEN
    ).filter(
        Q(deadline__gte=timezone.now().date()) | Q(deadline__isnull=True)
    )

    # Search filter
    if q:
        internships = internships.filter(
            Q(title__icontains=q) |
            Q(company_name__icontains=q) |
            Q(client__name__icontains=q) |
            Q(skills__icontains=q) |
            Q(location__icontains=q)
        )

    # Category filter
    if category:
        internships = internships.filter(skills__icontains=category)

    if location_filter:
        internships = internships.filter(location__icontains=location_filter)

    if duration_filter:
        internships = internships.filter(duration__icontains=duration_filter)

    stipend_min = None
    if stipend_min_str:
        try:
            stipend_min = float(stipend_min_str)
            internships = internships.filter(stipend__gte=stipend_min)
        except ValueError:
            stipend_min = None

    # Sorting
    if sort == 'stipend':
        internships = internships.order_by('-stipend', '-created_at')
    else:  # date
        internships = internships.order_by('-created_at')

    applied_internship_ids = set()
    saved_internship_ids = set()
    if request.user.is_authenticated and _is_participant_user(request.user):
        applied_internship_ids = set(request.user.applications.values_list('work_id', flat=True))
        saved_internship_ids = set(request.user.bookmarks.values_list('work_id', flat=True))

    current_filters = {}
    if q:
        current_filters["q"] = q
    if sort and sort != "date":
        current_filters["sort"] = sort
    if category:
        current_filters["category"] = category
    if location_filter:
        current_filters["location"] = location_filter
    if duration_filter:
        current_filters["duration"] = duration_filter
    if stipend_min_str:
        current_filters["stipend_min"] = stipend_min_str
    category_options = []
    seen_categories = set()
    for work in Work.objects.exclude(skills__isnull=True).exclude(skills__exact="").order_by("skills"):
        for raw_skill in work.skills.split(","):
            skill = raw_skill.strip()
            if not skill:
                continue
            key = skill.casefold()
            if key in seen_categories:
                continue
            seen_categories.add(key)
            category_options.append(skill)

    location_options = list(
        Work.objects.exclude(location__isnull=True)
        .exclude(location__exact="")
        .order_by("location")
        .values_list("location", flat=True)
        .distinct()
    )
    duration_options = list(
        Work.objects.exclude(duration__isnull=True)
        .exclude(duration__exact="")
        .order_by("duration")
        .values_list("duration", flat=True)
        .distinct()
    )

    context = {
        "internships": internships,
        "applied_internship_ids": applied_internship_ids,
        "saved_internship_ids": saved_internship_ids,
        "q": q,
        "sort": sort,
        "category": category,
        "location_filter": location_filter,
        "duration_filter": duration_filter,
        "stipend_min": stipend_min_str,
        "category_options": category_options,
        "location_options": location_options,
        "duration_options": duration_options,
        "view_mode": view_mode,
        "show_post": show_post,
        "can_post_internships": can_post_internships,
        "grid_query": urlencode({**current_filters, "view": "grid"}),
        "list_query": urlencode({**current_filters, "view": "list"}),
    }
    return render(request, "internships.html", context)


@login_required
def apply_internship_view(request, work_id):
    try:
        work = Work.objects.select_related('client', 'client__user').get(id=work_id, status=Work.Status.OPEN)
    except Work.DoesNotExist:
        messages.error(request, "Internship not found.")
        return redirect("internships")

    is_owner_client = _is_client_user(request.user) and work.client.user_id == request.user.id
    can_apply = _is_participant_user(request.user)
    application = Application.objects.filter(user=request.user, work=work).first() if can_apply else None
    has_applied = application is not None
    can_review = can_apply and has_applied
    is_saved = can_apply and Bookmark.objects.filter(user=request.user, work=work).exists()

    if request.method == "POST":
        if not can_apply:
            messages.error(request, "Only participant accounts can apply to internships.")
            return redirect("apply_internship", work_id=work_id)
        if not has_applied:
            application = Application.objects.create(
                user=request.user,
                work=work,
                status=Application.Status.PENDING
            )
            messages.success(request, f"Applied to {work.title}!")
            Activity.objects.create(
                user=request.user,
                activity_type=Activity.Type.APPLICATION,
                message=f"Applied to {work.title}",
                link=reverse("internships"),
            )
            Activity.objects.create(
                user=work.client.user,
                activity_type=Activity.Type.APPLICATION,
                message=f"{request.user.get_full_name() or request.user.username} applied to {work.title}",
                link=reverse("internship_applicants", kwargs={"work_id": work.id}),
            )
            participant_name = request.user.get_full_name() or request.user.username
            client_email_sent = _send_notification_email(
                subject=f"New application for {work.title}",
                message=(
                    f"Hello {work.display_company_name},\n\n"
                    f"{participant_name} applied to the internship '{work.title}' posted by you on SeasonShip.\n\n"
                    f"Review the application here:\n"
                    f"{request.build_absolute_uri(reverse('internship_applicants', kwargs={'work_id': work.id}))}\n\n"
                    "Regards,\n"
                    "SeasonShip"
                ),
                recipient_email=work.client.user.email,
            )
            if not client_email_sent and work.client.user.email:
                messages.warning(
                    request,
                    "Application saved, but the client email notification could not be sent.",
                )
            has_applied = True
        else:
            messages.info(request, f"You have already applied to {work.title}.")

    # Get reviews for this work
    reviews = Review.objects.filter(work=work).select_related('reviewer').order_by('-created_at')
    applicants_count = work.applications.count()

    similar_works = Work.objects.filter(status=Work.Status.OPEN).exclude(id=work.id)
    if work.skills:
        first_skill = work.skills.split(",")[0].strip()
        if first_skill:
            similar_works = similar_works.filter(
                Q(skills__icontains=first_skill) |
                Q(location__iexact=work.location) |
                Q(season__iexact=work.season)
            )
    elif work.location or work.season:
        similar_works = similar_works.filter(
            Q(location__iexact=work.location) |
            Q(season__iexact=work.season)
        )
    similar_works = similar_works.select_related("client", "client__user").order_by("-created_at")[:3]

    context = {
        "work": work,
        "has_applied": has_applied,
        "can_review": can_review,
        "application": application,
        "can_apply": can_apply,
        "is_owner_client": is_owner_client,
        "reviews": reviews,
        "applicants_count": applicants_count,
        "similar_works": similar_works,
        "is_saved": is_saved,
    }
    return render(request, "internship_detail.html", context)


@login_required
def submit_review_view(request, work_id):
    try:
        work = Work.objects.get(id=work_id)
    except Work.DoesNotExist:
        messages.error(request, "Internship not found.")
        return redirect("internships")

    if request.method == "POST":
        if not _is_participant_user(request.user):
            messages.error(request, "Only participants can submit reviews.")
            return redirect("apply_internship", work_id=work_id)
        if not Application.objects.filter(user=request.user, work=work).exists():
            messages.error(request, "You can only review internships you applied to.")
            return redirect("apply_internship", work_id=work_id)
        rating = request.POST.get("rating")
        comment = request.POST.get("comment", "").strip()

        if not rating:
            messages.error(request, "Please provide a rating.")
        else:
            try:
                rating = int(rating)
                if rating < 1 or rating > 5:
                    raise ValueError
            except ValueError:
                messages.error(request, "Invalid rating.")
                return redirect("apply_internship", work_id=work_id)

            # Check if user has already reviewed this work
            existing_review = Review.objects.filter(work=work, reviewer=request.user).first()
            if existing_review:
                existing_review.rating = rating
                existing_review.comment = comment
                existing_review.save()
                messages.success(request, "Review updated successfully!")
            else:
                Review.objects.create(
                    work=work,
                    reviewer=request.user,
                    rating=rating,
                    comment=comment,
                )
                messages.success(request, "Review submitted successfully!")

    return redirect("apply_internship", work_id=work_id)


@login_required
def reviews_view(request):
    search_query = request.GET.get("q", "").strip()
    selected_category = request.GET.get("category", "").strip()
    sort = request.GET.get("sort", "latest").strip()
    review_interactions_enabled = _review_interactions_ready()

    reviews = Review.objects.select_related("work", "reviewer", "work__client").order_by("-created_at")
    if review_interactions_enabled:
        reviews = reviews.prefetch_related(
            Prefetch(
                "comments",
                queryset=ReviewComment.objects.select_related("user", "parent", "parent__user"),
            ),
            Prefetch(
                "reactions",
                queryset=ReviewReaction.objects.select_related("user"),
            ),
        ).annotate(
            likes_count=Count(
                "reactions",
                filter=Q(reactions__value=ReviewReaction.Value.LIKE),
                distinct=True,
            ),
            dislikes_count=Count(
                "reactions",
                filter=Q(reactions__value=ReviewReaction.Value.DISLIKE),
                distinct=True,
            ),
            comments_count=Count("comments", distinct=True),
        )

    if search_query:
        reviews = reviews.filter(
            Q(work__title__icontains=search_query) |
            Q(work__company_name__icontains=search_query) |
            Q(work__client__name__icontains=search_query) |
            Q(comment__icontains=search_query) |
            Q(reviewer__username__icontains=search_query) |
            Q(reviewer__first_name__icontains=search_query) |
            Q(reviewer__last_name__icontains=search_query)
        )

    if selected_category:
        reviews = reviews.filter(work__skills__icontains=selected_category)

    if sort == "rating_high":
        reviews = reviews.order_by("-rating", "-created_at")
    elif sort == "rating_low":
        reviews = reviews.order_by("rating", "-created_at")
    elif sort == "oldest":
        reviews = reviews.order_by("created_at")
    else:
        sort = "latest"
        reviews = reviews.order_by("-created_at")

    category_names = []
    seen_categories = set()
    for work in Work.objects.exclude(skills__isnull=True).exclude(skills__exact="").order_by("skills"):
        for raw_skill in work.skills.split(","):
            skill = raw_skill.strip()
            if not skill:
                continue
            key = skill.casefold()
            if key in seen_categories:
                continue
            seen_categories.add(key)
            category_names.append(skill)

    for review in reviews:
        _build_review_interaction_state(review, request.user, review_interactions_enabled)

    total = reviews.count()

    context = {
        "reviews": reviews,
        "total_reviews": total,
        "categories_count": len(category_names),
        "categories": category_names,
        "search_query": search_query,
        "selected_category": selected_category,
        "sort": sort,
        "review_interactions_enabled": review_interactions_enabled,
    }
    return render(request, "reviews.html", context)


@login_required
def review_detail_view(request, review_id):
    review_interactions_enabled = _review_interactions_ready()

    reviews = Review.objects.select_related("work", "reviewer", "work__client")
    if review_interactions_enabled:
        reviews = reviews.prefetch_related(
            Prefetch(
                "comments",
                queryset=ReviewComment.objects.select_related("user", "parent", "parent__user"),
            ),
            Prefetch(
                "reactions",
                queryset=ReviewReaction.objects.select_related("user"),
            ),
        ).annotate(
            likes_count=Count(
                "reactions",
                filter=Q(reactions__value=ReviewReaction.Value.LIKE),
                distinct=True,
            ),
            dislikes_count=Count(
                "reactions",
                filter=Q(reactions__value=ReviewReaction.Value.DISLIKE),
                distinct=True,
            ),
            comments_count=Count("comments", distinct=True),
        )

    try:
        review = reviews.get(id=review_id)
    except Review.DoesNotExist:
        messages.error(request, "Review not found.")
        return redirect("reviews")

    _build_review_interaction_state(review, request.user, review_interactions_enabled)
    _build_review_comment_threads(review)

    context = {
        "review": review,
        "review_interactions_enabled": review_interactions_enabled,
    }
    return render(request, "review_detail.html", context)


@login_required
def internship_applicants_view(request, work_id):
    if not _is_client_user(request.user):
        messages.error(request, "Only client accounts can review applicants.")
        return redirect("internships")

    try:
        work = Work.objects.select_related("client", "client__user").get(id=work_id, client=request.user.client_profile)
    except Work.DoesNotExist:
        messages.error(request, "You can only view applicants for your own internships.")
        return redirect("internships")

    applications = (
        Application.objects.select_related("user")
        .filter(work=work)
        .order_by("-applied_at")
    )

    context = {
        "work": work,
        "applications": applications,
    }
    return render(request, "internship_applicants.html", context)


@login_required
def update_application_status_view(request, application_id, status):
    if request.method != "POST":
        return redirect("home")

    if not _is_client_user(request.user):
        messages.error(request, "Only client accounts can update application decisions.")
        return redirect("internships")

    if status not in {Application.Status.ACCEPTED, Application.Status.REJECTED}:
        messages.error(request, "Invalid application status.")
        return redirect("internships")

    try:
        application = Application.objects.select_related("work", "user", "work__client").get(
            id=application_id,
            work__client=request.user.client_profile,
        )
    except Application.DoesNotExist:
        messages.error(request, "Application not found for your internships.")
        return redirect("internships")

    if application.status == Application.Status.ACCEPTED:
        messages.info(request, "Accepted applications are locked and cannot be changed.")
        return redirect("internship_applicants", work_id=application.work.id)

    if application.status == status:
        messages.info(request, f"Application is already marked as {application.get_status_display().lower()}.")
        return redirect("internship_applicants", work_id=application.work.id)

    application.status = status
    application.save(update_fields=["status"])

    decision_text = "accepted" if status == Application.Status.ACCEPTED else "rejected"
    messages.success(request, f"Application {decision_text}.")
    Activity.objects.create(
        user=application.user,
        activity_type=Activity.Type.APPLICATION,
        message=f"Your application for {application.work.title} was {decision_text}",
        link=reverse("apply_internship", kwargs={"work_id": application.work.id}),
    )
    participant_email_sent = _send_notification_email(
        subject=f"Update on your application for {application.work.title}",
        message=(
            f"Hello {application.user.get_full_name() or application.user.username},\n\n"
            f"Your application for '{application.work.title}' at "
            f"{application.work.display_company_name} was {decision_text}.\n\n"
            f"View the internship here:\n"
            f"{request.build_absolute_uri(reverse('apply_internship', kwargs={'work_id': application.work.id}))}\n\n"
            "Regards,\n"
            "SeasonShip"
        ),
        recipient_email=application.user.email,
    )
    if not participant_email_sent and application.user.email:
        messages.warning(
            request,
            "Application updated, but the participant email notification could not be sent.",
        )
    return redirect("internship_applicants", work_id=application.work.id)


@login_required
def submit_review_reaction_view(request, review_id, reaction_type):
    if request.method != "POST":
        return redirect("reviews")

    fallback_url = reverse("reviews")

    if not _review_interactions_ready():
        messages.error(request, "Review reactions are not available until the latest migration is applied.")
        return redirect(_safe_redirect_target(request, fallback_url))

    if not _is_participant_user(request.user):
        messages.error(request, "Only participant accounts can react to reviews.")
        return redirect(_safe_redirect_target(request, fallback_url))

    if reaction_type not in {ReviewReaction.Value.LIKE, ReviewReaction.Value.DISLIKE}:
        messages.error(request, "Invalid reaction.")
        return redirect(_safe_redirect_target(request, fallback_url))

    try:
        review = Review.objects.select_related("reviewer").get(id=review_id)
    except Review.DoesNotExist:
        messages.error(request, "Review not found.")
        return redirect(_safe_redirect_target(request, fallback_url))

    reaction, created = ReviewReaction.objects.get_or_create(
        review=review,
        user=request.user,
        defaults={"value": reaction_type},
    )

    if not created:
        if reaction.value == reaction_type:
            reaction.delete()
            messages.success(request, "Reaction removed.")
            return redirect(_safe_redirect_target(request, fallback_url))
        reaction.value = reaction_type
        reaction.save(update_fields=["value"])

    messages.success(request, "Reaction saved.")
    return redirect(_safe_redirect_target(request, fallback_url))


@login_required
def submit_review_comment_view(request, review_id):
    if request.method != "POST":
        return redirect("reviews")

    fallback_url = reverse("reviews")

    if not _review_interactions_ready():
        messages.error(request, "Review comments are not available until the latest migration is applied.")
        return redirect(_safe_redirect_target(request, fallback_url))

    comment = request.POST.get("comment", "").strip()
    parent_comment_id = request.POST.get("parent_comment_id", "").strip()
    if not comment:
        messages.error(request, "Comment cannot be empty.")
        return redirect(_safe_redirect_target(request, fallback_url))

    try:
        review = Review.objects.select_related("work", "work__client", "work__client__user").get(id=review_id)
    except Review.DoesNotExist:
        messages.error(request, "Review not found.")
        return redirect(_safe_redirect_target(request, fallback_url))

    if not _can_comment_on_review(request.user, review):
        messages.error(request, "You do not have permission to comment on this review.")
        return redirect(_safe_redirect_target(request, fallback_url))

    parent_comment = None
    if parent_comment_id:
        try:
            parent_comment = ReviewComment.objects.get(id=parent_comment_id, review=review)
        except ReviewComment.DoesNotExist:
            messages.error(request, "The comment you are replying to no longer exists.")
            return redirect(_safe_redirect_target(request, fallback_url))

    ReviewComment.objects.create(
        review=review,
        user=request.user,
        parent=parent_comment,
        comment=comment,
    )
    messages.success(request, "Reply added." if parent_comment else "Comment added.")
    return redirect(_safe_redirect_target(request, fallback_url))


@login_required
def participant_profile_view(request, user_id):
    try:
        participant = User.objects.get(id=user_id, role=User.Role.PARTICIPANT)
    except User.DoesNotExist:
        messages.error(request, "Participant not found.")
        return redirect("home")

    participant_profile = getattr(participant, "participant_profile", None)
    portfolio_items = participant.portfolio_items.select_related("work").order_by("-completion_date", "-id")
    reviews_written = participant.reviews.select_related("work").order_by("-created_at")
    recent_applications = (
        participant.applications
        .select_related("work", "work__client")
        .order_by("-applied_at")[:6]
    )
    accepted_count = participant.applications.filter(status=Application.Status.ACCEPTED).count()
    pending_count = participant.applications.filter(status=Application.Status.PENDING).count()
    rejected_count = participant.applications.filter(status=Application.Status.REJECTED).count()

    context = {
        "participant": participant,
        "participant_profile": participant_profile,
        "portfolio_items": portfolio_items,
        "reviews_written": reviews_written,
        "recent_applications": recent_applications,
        "applications_count": participant.applications.count(),
        "portfolio_count": portfolio_items.count(),
        "accepted_count": accepted_count,
        "pending_count": pending_count,
        "rejected_count": rejected_count,
    }
    return render(request, "participant_profile.html", context)


def logout_view(request):
    logout(request)
    return redirect("login")


@login_required
def my_applications_view(request):
    if _is_participant_user(request.user):
        applications = (
            request.user.applications
            .select_related("work", "work__client", "work__client__user")
            .order_by("-applied_at")
        )
        context = {
            "page_title": "My Applications",
            "page_subtitle": "Track every internship you have applied to and keep an eye on the latest status.",
            "applications": applications,
            "is_participant": True,
        }
    else:
        applications = (
            Application.objects
            .select_related("user", "work", "work__client", "work__client__user")
            .filter(work__client=request.user.client_profile)
            .order_by("-applied_at")
        ) if _is_client_user(request.user) else Application.objects.none()
        context = {
            "page_title": "My Applications",
            "page_subtitle": "Review the applications received across your posted internships.",
            "applications": applications,
            "is_participant": False,
        }
    return render(request, "my_applications.html", context)


@login_required
def manage_account_view(request):
    user = request.user
    is_client = _is_client_user(user)
    client_profile = user.client_profile if is_client else None

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "profile":
            profile_form = AccountBasicsForm(request.POST, instance=user)
            client_form = ClientSettingsForm(request.POST, instance=client_profile) if is_client else None
            password_form = PasswordUpdateForm()
            if profile_form.is_valid() and (not is_client or client_form.is_valid()):
                profile_form.save()
                if is_client and client_form:
                    client_form.save()
                messages.success(request, "Account details updated successfully.")
                Activity.objects.create(
                    user=user,
                    activity_type=Activity.Type.PROFILE,
                    message="Updated account settings",
                    link=reverse("manage_account"),
                )
                return redirect("manage_account")
        elif action == "password":
            profile_form = AccountBasicsForm(instance=user)
            client_form = ClientSettingsForm(instance=client_profile) if is_client else None
            password_form = PasswordUpdateForm(request.POST)
            if password_form.is_valid():
                current_password = password_form.cleaned_data["current_password"]
                new_password = password_form.cleaned_data["new_password"]
                confirm_password = password_form.cleaned_data["confirm_password"]

                if not user.check_password(current_password):
                    password_form.add_error("current_password", "Current password is incorrect.")
                elif new_password != confirm_password:
                    password_form.add_error("confirm_password", "New passwords do not match.")
                elif len(new_password) < 8:
                    password_form.add_error("new_password", "Use at least 8 characters for the new password.")
                else:
                    user.set_password(new_password)
                    user.save(update_fields=["password"])
                    update_session_auth_hash(request, user)
                    messages.success(request, "Password updated successfully.")
                    return redirect("manage_account")
        else:
            profile_form = AccountBasicsForm(instance=user)
            client_form = ClientSettingsForm(instance=client_profile) if is_client else None
            password_form = PasswordUpdateForm()
    else:
        profile_form = AccountBasicsForm(instance=user)
        client_form = ClientSettingsForm(instance=client_profile) if is_client else None
        password_form = PasswordUpdateForm()

    context = {
        "user_obj": user,
        "is_client": is_client,
        "profile_form": profile_form,
        "client_form": client_form,
        "password_form": password_form,
    }
    return render(request, "manage_account.html", context)


@login_required
def seasons_view(request):
    return redirect("internships")


# ---------- Portfolio + profile ----------

class ProfileForm(forms.ModelForm):
    bio = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 4, "placeholder": "Tell us about yourself"}),
        label="About you",
    )
    skills = forms.CharField(
        required=False,
        widget=forms.TextInput(
            attrs={"placeholder": "Comma-separated skills, e.g. React, Django, SQL"}
        ),
        label="Skills",
    )
    headline = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "e.g. Full-stack developer building practical products"}),
        label="Headline",
    )
    institution = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Your college or school"}),
        label="Institution",
    )
    graduation_year = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "e.g. Class of 2026"}),
        label="Graduation",
    )
    resume_file = forms.FileField(required=False, label="Resume / portfolio file")

    class Meta:
        model = User
        fields = ["first_name", "last_name", "email"]


class AccountBasicsForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["first_name", "last_name", "email"]


class ClientSettingsForm(forms.ModelForm):
    class Meta:
        model = Client
        fields = ["name", "client_type", "website", "location", "description", "logo_url"]


class PasswordUpdateForm(forms.Form):
    current_password = forms.CharField(widget=forms.PasswordInput(), label="Current password")
    new_password = forms.CharField(widget=forms.PasswordInput(), label="New password")
    confirm_password = forms.CharField(widget=forms.PasswordInput(), label="Confirm new password")


class PortfolioItemForm(forms.ModelForm):
    tech_stack = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Comma-separated skills, e.g. Python, Figma, PostgreSQL"}),
        label="Tech stack",
    )

    class Meta:
        model = Portfolio
        fields = [
            "title",
            "role",
            "description",
            "tech_stack",
            "project_url",
            "attachment",
            "self_rating",
            "completion_date",
        ]
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "Project title"}),
            "role": forms.TextInput(attrs={"placeholder": "Your role in the project"}),
            "description": forms.Textarea(attrs={"rows": 4, "placeholder": "What you built, impact, and key highlights"}),
            "project_url": forms.URLInput(attrs={"placeholder": "https://github.com/... or live demo"}),
            "completion_date": forms.DateInput(attrs={"type": "date"}),
        }


def _get_participant_profile(user):
    profile, _ = ParticipantProfile.objects.get_or_create(user=user)
    return profile


def _calculate_profile_completion(user, profile, projects_count):
    checks = [
        bool(user.first_name or user.last_name),
        bool(user.email),
        bool(profile.headline),
        bool(profile.bio),
        bool(profile.skills_list),
        bool(profile.resume_file),
        projects_count > 0,
    ]
    return round((sum(checks) / len(checks)) * 100) if checks else 0


def _derive_client_specialties(client):
    specialties = []
    if client.client_type:
        specialties.append(client.get_client_type_display())
    if client.location:
        specialties.append(client.location)
    if client.description:
        raw_parts = client.description.replace("\n", ",").split(",")
        for part in raw_parts:
            cleaned = part.strip(" .:-")
            if len(cleaned) < 4:
                continue
            lowered = cleaned.casefold()
            if lowered in {item.casefold() for item in specialties}:
                continue
            specialties.append(cleaned)
            if len(specialties) >= 6:
                break
    return specialties[:6]


@login_required
def portfolio_view(request):
    user = request.user

    if _is_client_user(user):
        client = user.client_profile
        client_works = client.works.order_by("-created_at")
        open_works = client_works.filter(status=Work.Status.OPEN)
        pending_reviews = Application.objects.filter(
            work__client=client,
            status=Application.Status.PENDING,
        ).count()
        specialties = _derive_client_specialties(client)
        context = {
            "is_client_portfolio": True,
            "client_profile": client,
            "client_specialties": specialties,
            "client_works": client_works,
            "featured_work": client_works.first(),
            "projects_count": client_works.count(),
            "skills_count": len(specialties),
            "reviews_count": Review.objects.filter(work__client=client).count(),
            "profile_completion": 100 if client.description and client.website and client.location else 75,
            "open_roles_count": open_works.count(),
            "pending_reviews_count": pending_reviews,
            "user_obj": user,
        }
        return render(request, "portfolio.html", context)

    profile = _get_participant_profile(user)
    portfolio_items = user.portfolio_items.select_related("work").order_by("-self_rating", "-completion_date", "-id")
    skills = profile.skills_list

    profile_form = ProfileForm(
        instance=user,
        initial={
            "headline": profile.headline or "",
            "bio": profile.bio or "",
            "skills": ", ".join(skills),
            "institution": profile.institution or "",
            "graduation_year": profile.graduation_year or "",
        },
        prefix="profile",
    )
    project_form = PortfolioItemForm(prefix="project")

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "save_profile":
            profile_form = ProfileForm(
                request.POST,
                request.FILES,
                instance=user,
                prefix="profile",
            )
            if profile_form.is_valid():
                profile_form.save()
                profile.headline = profile_form.cleaned_data.get("headline")
                profile.bio = profile_form.cleaned_data.get("bio")
                profile.skills = profile_form.cleaned_data.get("skills")
                profile.institution = profile_form.cleaned_data.get("institution")
                profile.graduation_year = profile_form.cleaned_data.get("graduation_year")
                if profile_form.cleaned_data.get("resume_file"):
                    profile.resume_file = profile_form.cleaned_data.get("resume_file")
                profile.save()
                Activity.objects.create(
                    user=user,
                    activity_type=Activity.Type.PROFILE,
                    message="Updated portfolio profile",
                    link=reverse("portfolio"),
                )
                messages.success(request, "Portfolio profile updated.")
                return redirect("portfolio")
        elif action == "add_project":
            project_form = PortfolioItemForm(request.POST, request.FILES, prefix="project")
            if project_form.is_valid():
                project = project_form.save(commit=False)
                project.user = user
                project.save()
                Activity.objects.create(
                    user=user,
                    activity_type=Activity.Type.OTHER,
                    message=f"Added portfolio project: {project.title}",
                    link=reverse("portfolio"),
                )
                messages.success(request, "Project added to portfolio.")
                return redirect("portfolio")

    projects_count = portfolio_items.count()
    profile_completion = _calculate_profile_completion(user, profile, projects_count)
    featured_project = portfolio_items.first()
    context = {
        "user_obj": user,
        "profile": profile,
        "skills": skills,
        "profile_completion": profile_completion,
        "projects_count": projects_count,
        "skills_count": len(skills),
        "reviews_count": user.reviews.count(),
        "portfolio_items": portfolio_items,
        "featured_project": featured_project,
        "profile_form": profile_form,
        "project_form": project_form,
    }
    return render(request, "portfolio.html", context)


@login_required
def edit_profile_view(request):
    user = request.user
    profile = _get_participant_profile(user)

    initial = {
        "headline": profile.headline or "",
        "skills": ", ".join(profile.skills_list),
        "bio": profile.bio or "",
        "institution": profile.institution or "",
        "graduation_year": profile.graduation_year or "",
    }

    if request.method == "POST":
        form = ProfileForm(request.POST, request.FILES, instance=user, initial=initial)
        if form.is_valid():
            changed_fields = form.changed_data
            form.save()
            profile.headline = form.cleaned_data.get("headline")
            profile.bio = form.cleaned_data.get("bio")
            profile.skills = form.cleaned_data.get("skills")
            profile.institution = form.cleaned_data.get("institution")
            profile.graduation_year = form.cleaned_data.get("graduation_year")
            if form.cleaned_data.get("resume_file"):
                profile.resume_file = form.cleaned_data.get("resume_file")
            profile.save()
            messages.success(request, "Profile updated.")

            # Log activity for profile update
            if changed_fields:
                message = "Updated profile"
                if len(changed_fields) == 1:
                    message = f"Updated profile field: {changed_fields[0]}"
                else:
                    message = f"Updated profile fields: {', '.join(changed_fields)}"
                Activity.objects.create(
                    user=request.user,
                    activity_type=Activity.Type.PROFILE,
                    message=message,
                    link=reverse("portfolio"),
                )

            return redirect("portfolio")
    else:
        form = ProfileForm(instance=user, initial=initial)

    return render(request, "edit_profile.html", {"form": form})


@login_required
def saved_view(request):
    if not _is_participant_user(request.user):
        messages.info(request, "Saved internships are available for participant accounts.")
        return redirect("internships")

    saved_items = (
        request.user.bookmarks
        .select_related("work", "work__client", "work__client__user")
        .order_by("-created_at")
    )
    context = {
        "saved_items": saved_items,
        "saved_count": saved_items.count(),
        "applied_internship_ids": set(request.user.applications.values_list("work_id", flat=True)),
    }
    return render(request, "saved.html", context)


@login_required
def save_internship_view(request, work_id):
    if not _is_participant_user(request.user):
        messages.error(request, "Only participant accounts can save internships.")
        return redirect("internships")

    try:
        work = Work.objects.select_related("client", "client__user").get(id=work_id, status=Work.Status.OPEN)
    except Work.DoesNotExist:
        messages.error(request, "Internship not found.")
        return redirect("internships")

    bookmark, created = Bookmark.objects.get_or_create(user=request.user, work=work)
    if created:
        Activity.objects.create(
            user=request.user,
            activity_type=Activity.Type.SAVED,
            message=f"Saved internship: {work.title}",
            link=reverse("saved"),
        )
        messages.success(request, "Internship saved.")
    else:
        messages.info(request, "This internship is already in your saved list.")
    return redirect("saved")


@login_required
def remove_saved_internship_view(request, work_id):
    if not _is_participant_user(request.user):
        messages.error(request, "Only participant accounts can manage saved internships.")
        return redirect("internships")

    deleted, _ = Bookmark.objects.filter(user=request.user, work_id=work_id).delete()
    if deleted:
        messages.success(request, "Internship removed from saved list.")
    else:
        messages.info(request, "That internship was not in your saved list.")
    return redirect("saved")


@login_required
def season_detail_view(request, season_name):
    return redirect("internships")
