from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, NamedTuple

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.http.request import split_domain_port

if TYPE_CHECKING:
    from django.contrib.sites.models import Site
    from django.http import HttpRequest

    from .models import SiteSettings


class SiteLookup(NamedTuple):
    """How to find the current site: by `site_id` when set, otherwise by `host`."""

    site_id: int | None
    host: str | None


# Rows fetched within the current unit of work (a request or a Celery task); `None`
# outside one. Never process-wide: the scope is dropped when the unit of work ends.
_unit_of_work_cache: ContextVar[dict[tuple, Any] | None] = ContextVar(
    "current_site_cache", default=None
)


@contextmanager
def current_site_cache() -> Iterator[None]:
    """Reuse the current site and its settings for one unit of work.

    Open it around a whole request or task. Inside, `fetch_current_site` and
    `fetch_current_site_settings` query once and then return the same row. Data
    written to the site later in the same unit of work is not re-read; that is the
    same staleness a replica read has.
    """
    token = _unit_of_work_cache.set({})
    try:
        yield
    finally:
        _unit_of_work_cache.reset(token)


def get_site_lookup(request: "HttpRequest | None" = None) -> SiteLookup:
    """Identify the current site by `SITE_ID`, else by the request host, no query."""
    if site_id := getattr(settings, "SITE_ID", None):
        return SiteLookup(site_id=site_id, host=None)
    if request is None:
        raise ImproperlyConfigured(
            "You're using the Django sites framework without having"
            " set the SITE_ID setting. Create a site in your database and"
            " set the SITE_ID setting or pass a request to fix this error."
        )
    return SiteLookup(site_id=None, host=request.get_host())


def fetch_current_site(
    request: "HttpRequest | None" = None,
    database_connection_name: str | None = None,
) -> "Site":
    """Fetch the current site from the database.

    Outside `current_site_cache` every call runs a query; inside it, the row is
    fetched once per unit of work. In the GraphQL layer prefer the
    `get_site_promise` dataloader.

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
    lookup = get_site_lookup(request)
    database_connection_name = (
        database_connection_name or settings.DATABASE_CONNECTION_REPLICA_NAME
    )
    cache = _unit_of_work_cache.get()
    cache_key = (model, lookup, database_connection_name)
    if cache is not None and cache_key in cache:
        return cache[cache_key]

    queryset = model.objects.using(database_connection_name)
    if lookup.host is None:
        instance = queryset.get(**{f"{site_lookup_prefix}pk": lookup.site_id})
    else:
        domain_lookup = f"{site_lookup_prefix}domain__iexact"
        try:
            instance = queryset.get(**{domain_lookup: lookup.host})
        except model.DoesNotExist:
            domain, _port = split_domain_port(lookup.host)
            instance = queryset.get(**{domain_lookup: domain})

    if cache is not None:
        cache[cache_key] = instance
    return instance
