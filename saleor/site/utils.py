from typing import TYPE_CHECKING, Any

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.http.request import split_domain_port

if TYPE_CHECKING:
    from django.contrib.sites.models import Site
    from django.http import HttpRequest

    from .models import SiteSettings


def fetch_current_site(
    request: "HttpRequest | None" = None,
    database_connection_name: str | None = None,
) -> "Site":
    """Fetch the current site from the database.

    Nothing is cached: every call runs a query, so the result reflects the latest
    committed row. Fetch once per unit of work and pass the result down instead of
    calling this in a loop. In the GraphQL layer use the `get_site_promise`
    dataloader instead.

    The site is picked by `SITE_ID` when it is set, otherwise by the request host
    (with, then without, the port). Reads go to the replica unless
    `database_connection_name` says otherwise.

    Models are resolved through the app registry so this module can be imported
    before Django is set up (ASGI middleware).
    """
    return _get_current(
        apps.get_model("sites", "Site"), "", request, database_connection_name
    )


def fetch_current_site_settings(
    request: "HttpRequest | None" = None,
    database_connection_name: str | None = None,
) -> "SiteSettings":
    """Fetch the current site's settings from the database; see `fetch_current_site`.

    Use `.site` on the result when the site is needed too (one more query).
    """
    return _get_current(
        apps.get_model("site", "SiteSettings"),
        "site__",
        request,
        database_connection_name,
    )


def _get_current(
    model: Any,
    site_lookup_prefix: str,
    request: "HttpRequest | None",
    database_connection_name: str | None,
):
    queryset = model.objects.using(
        database_connection_name or settings.DATABASE_CONNECTION_REPLICA_NAME
    )
    if site_id := getattr(settings, "SITE_ID", None):
        return queryset.get(**{f"{site_lookup_prefix}pk": site_id})

    if request is None:
        raise ImproperlyConfigured(
            "You're using the Django sites framework without having"
            " set the SITE_ID setting. Create a site in your database and"
            " set the SITE_ID setting or pass a request to fix this error."
        )

    domain_lookup = f"{site_lookup_prefix}domain__iexact"
    host = request.get_host()
    try:
        return queryset.get(**{domain_lookup: host})
    except model.DoesNotExist:
        domain, _port = split_domain_port(host)
        return queryset.get(**{domain_lookup: domain})
