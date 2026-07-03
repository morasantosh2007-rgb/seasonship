"""
URL configuration for seasonship project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path
from core import views   # import views from your core app

urlpatterns = [
    path("admin/", admin.site.urls),

    # Home page
    path("", views.home_view, name="home"),

    # Login page
    path("login/", views.login_view, name="login"),
    path('signup/', views.signup_view, name='signup'),

    # Logout
    path("logout/", views.logout_view, name="logout"),

     # Internships page
    path("internships/", views.internships_view, name="internships"),
    path("internships/apply/<int:work_id>/", views.apply_internship_view, name="apply_internship"),
    path("internships/review/<int:work_id>/", views.submit_review_view, name="submit_review"),
    path("internships/<int:work_id>/applicants/", views.internship_applicants_view, name="internship_applicants"),
    path("applications/<int:application_id>/<str:status>/", views.update_application_status_view, name="update_application_status"),
    path("reviews/<int:review_id>/react/<str:reaction_type>/", views.submit_review_reaction_view, name="submit_review_reaction"),
    path("reviews/<int:review_id>/comment/", views.submit_review_comment_view, name="submit_review_comment"),
    path("reviews/<int:review_id>/", views.review_detail_view, name="review_detail"),

    path("reviews/", views.reviews_view, name="reviews"),
    path("seasons/", views.seasons_view, name="seasons"),
    path("seasons/<str:season_name>/", views.season_detail_view, name="season_detail"),
    path("applications/", views.my_applications_view, name="my_applications"),
    path("account/", views.manage_account_view, name="manage_account"),
    path("portfolio/", views.portfolio_view, name="portfolio"),
    path("participants/<int:user_id>/", views.participant_profile_view, name="participant_profile"),
    path("portfolio/edit/", views.edit_profile_view, name="edit_profile"),
    path("saved/", views.saved_view, name="saved"),
    path("saved/add/<int:work_id>/", views.save_internship_view, name="save_internship"),
    path("saved/remove/<int:work_id>/", views.remove_saved_internship_view, name="remove_saved_internship"),

]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
