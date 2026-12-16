"""A hack to allow safe clearing of the cache in django.contrib.sites.

Since django.contrib.sites may not be thread-safe when there are
multiple instances of the application server, we're patching it with
a thread-safe structure and methods that use it underneath.

DEPRECATED: do not add new readers of `Site.objects.get_current()` or
`get_current_site()`. Nothing should rely on this cache:

- `THREADED_SITE_CACHE` is a plain per-process dict with no TTL and no eviction;
  an entry lives until the process restarts.
- It is not invalidated when `Site` or `SiteSettings` is saved. Django's own
  `clear_site_cache` signal handler clears Django's `SITE_CACHE`, not this dict.
- On a miss it may load from the read replica, so it can cache a lagging value.
- `Site.objects.clear_cache()` empties it only in the calling process, and only a
  few code paths call it, so freshness differs randomly between pods.

Use the GraphQL dataloader (`get_site_promise(info.context)`) or fetch
`SiteSettings` from the database (or receive it from the caller) instead.

Existing readers are marked with `TODO(legacy-site-cache)`. Remove this module
once they are migrated.
"""

import threading

from django.contrib.sites.models import Site, SiteManager
from django.core.exceptions import ImproperlyConfigured
from django.http.request import split_domain_port

lock = threading.Lock()
with lock:
    THREADED_SITE_CACHE: dict[str | int, Site] = {}


def new_get_current(self, request=None):
    """Return the cached current site; may be stale, see module docstring."""
    from django.conf import settings

    from ..graphql.core.context import get_database_connection_name

    if getattr(settings, "SITE_ID", ""):
        site_id = settings.SITE_ID
        if site_id not in THREADED_SITE_CACHE:
            with lock:
                site = (
                    self.prefetch_related("settings")
                    .using(settings.DATABASE_CONNECTION_REPLICA_NAME)
                    .filter(pk=site_id)[0]
                )
                THREADED_SITE_CACHE[site_id] = site
        return THREADED_SITE_CACHE[site_id]
    if request:
        host = request.get_host()
        try:
            # First attempt to look up the site by host with or without port.
            if host not in THREADED_SITE_CACHE:
                with lock:
                    database_connection_name = get_database_connection_name(request)
                    site = (
                        self.prefetch_related("settings")
                        .using(database_connection_name)
                        .filter(domain__iexact=host)[0]
                    )
                    THREADED_SITE_CACHE[host] = site
            return THREADED_SITE_CACHE[host]
        except Site.DoesNotExist:
            # Fallback to looking up site after stripping port from the host.
            domain, dummy_port = split_domain_port(host)
            if domain not in THREADED_SITE_CACHE:
                with lock:
                    site = (
                        self.prefetch_related("settings")
                        .using(settings.DATABASE_CONNECTION_REPLICA_NAME)
                        .filter(domain__iexact=domain)[0]
                    )
                    THREADED_SITE_CACHE[domain] = site
        return THREADED_SITE_CACHE[domain]

    raise ImproperlyConfigured(
        "You're using the Django sites framework without having"
        " set the SITE_ID setting. Create a site in your database and"
        " set the SITE_ID setting or pass a request to"
        " Site.objects.get_current() to fix this error."
    )


def new_clear_cache(self):
    """Clear the site cache in the current process only."""
    global THREADED_SITE_CACHE
    with lock:
        THREADED_SITE_CACHE = {}


def new_get_by_natural_key(self, domain):
    return self.prefetch_related("settings").filter(domain__iexact=domain)[0]


def patch_contrib_sites():
    SiteManager.get_current = new_get_current  # type: ignore[method-assign] # hack
    SiteManager.clear_cache = new_clear_cache  # type: ignore[method-assign] # hack
    SiteManager.get_by_natural_key = new_get_by_natural_key  # type: ignore[method-assign] # hack # noqa: E501
