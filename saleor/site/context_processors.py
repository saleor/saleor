from typing import TYPE_CHECKING

from django.db.models import prefetch_related_objects

from .utils import fetch_current_site

if TYPE_CHECKING:
    from django.http.request import HttpRequest


def site(request: "HttpRequest") -> dict:
    """Add site settings to the context under the 'site' key."""
    site = fetch_current_site(request)
    prefetch_related_objects([site], "settings__translations")
    return {"site": site}
