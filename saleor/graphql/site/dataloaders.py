from collections.abc import Callable
from functools import partial, reduce
from typing import TypeVar

from django.conf import settings
from django.contrib.sites.models import Site
from django.core.exceptions import ImproperlyConfigured
from django.db.models import Q
from django.http.request import split_domain_port
from measurement.measures import Weight
from promise import Promise

from ...core.utils import build_absolute_uri, get_domain
from ...core.weight import convert_weight_to_default_weight_unit
from ...site.utils import get_site_lookup
from ..core.dataloaders import DataLoader


class SiteByIdLoader(DataLoader[int, Site]):
    context_key = "site_by_id"

    def batch_load(self, keys):
        sites_mapped = Site.objects.using(self.database_connection_name).in_bulk(keys)
        return [sites_mapped.get(site_id) for site_id in keys]


class SiteByHostLoader(DataLoader[str, Site]):
    context_key = "site_by_host"

    def batch_load(self, keys):
        # simulate non existing `domain__iexact__in`
        q_list = (Q(domain__iexact=k) for k in keys)
        q_list = reduce(lambda a, b: a | b, q_list)
        sites = Site.objects.using(self.database_connection_name).filter(q_list)
        sites_mapped = {s.domain.lower(): s for s in sites}
        return [sites_mapped.get(host.lower()) for host in keys]


def get_site_promise(request) -> Promise[Site]:
    lookup = get_site_lookup(request)
    if lookup.host is None:
        return SiteByIdLoader(request).load(lookup.site_id)

    return (
        SiteByHostLoader(request)
        .load(lookup.host)
        .then(partial(ensure_that_site_is_not_none, request, lookup.host))
    )


def get_domain_promise(request) -> Promise[str]:
    """Resolve the API domain, skipping the site lookup when `PUBLIC_URL` is set."""
    if settings.PUBLIC_URL:
        return Promise.resolve(get_domain())
    return get_site_promise(request).then(get_domain)


def build_absolute_uri_promise(request, location: str) -> Promise[str]:
    return get_domain_promise(request).then(partial(build_absolute_uri, location))


def convert_weight_to_default_weight_unit_promise(
    request, weight: Weight | None
) -> Promise[Weight | None]:
    return get_site_promise(request).then(
        lambda site: convert_weight_to_default_weight_unit(
            weight, site.settings.default_weight_unit
        )
    )


def execute_callback_if_site_not_none(site):
    if site is None:
        raise ImproperlyConfigured(
            'You\'re using the Django "sites framework" without having '
            "set the SITE_ID setting. Create a site in your database and "
            "set the SITE_ID setting."
        )

    return site


def ensure_that_site_is_not_none(request, host, site):
    if site is None:
        domain = split_domain_port(host)[0]
        return (
            SiteByHostLoader(request)
            .load(domain)
            .then(partial(execute_callback_if_site_not_none))
        )

    return execute_callback_if_site_not_none(site)


T = TypeVar("T")


def load_site_callback[T](func: Callable[..., T]) -> Callable[..., Promise[T]]:
    def _wrapper(root, info, *args, **kwargs):
        return get_site_promise(info.context).then(
            partial(func, root, info, *args, **kwargs)
        )

    return _wrapper
