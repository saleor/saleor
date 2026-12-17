import pytest
from django.core.exceptions import ImproperlyConfigured

from ..utils import (
    SiteLookup,
    current_site_cache,
    fetch_current_site,
    fetch_current_site_settings,
    get_site_lookup,
)


def test_fetch_current_site(site_settings):
    # when
    result = fetch_current_site()

    # then
    assert result == site_settings.site
    assert result.settings == site_settings


def test_fetch_current_site_returns_latest_settings(site_settings):
    # given
    fetch_current_site_settings()
    new_header_text = "Updated header"
    site_settings.header_text = new_header_text
    site_settings.save(update_fields=["header_text"])

    # when
    result = fetch_current_site_settings()

    # then
    assert result.header_text == new_header_text


def test_fetch_current_site_by_request_host(site_settings, settings, rf):
    # given
    settings.SITE_ID = None
    request = rf.get("/", HTTP_HOST=site_settings.site.domain)

    # when
    result = fetch_current_site(request)

    # then
    assert result == site_settings.site


def test_fetch_current_site_by_request_host_without_port(site_settings, settings, rf):
    # given
    settings.SITE_ID = None
    settings.ALLOWED_HOSTS += [f"{site_settings.site.domain}:8000"]
    request = rf.get("/", HTTP_HOST=f"{site_settings.site.domain}:8000")

    # when
    result = fetch_current_site(request)

    # then
    assert result == site_settings.site


def test_fetch_current_site_without_site_id_and_request(settings):
    # given
    settings.SITE_ID = None

    # when & then
    with pytest.raises(ImproperlyConfigured, match="set the SITE_ID setting"):
        fetch_current_site()


def test_fetch_current_site_queries_once_within_cache(
    site_settings, django_assert_num_queries
):
    # given
    with current_site_cache():
        # when
        with django_assert_num_queries(1):
            first = fetch_current_site()
            second = fetch_current_site()

    # then
    assert first is second
    assert first == site_settings.site


def test_fetch_current_site_queries_each_call_outside_cache(
    site_settings, django_assert_num_queries
):
    # when
    with django_assert_num_queries(2):
        fetch_current_site()
        fetch_current_site()


def test_current_site_cache_is_dropped_on_exit(site_settings):
    # given
    with current_site_cache():
        cached = fetch_current_site_settings()

    # when
    with current_site_cache():
        result = fetch_current_site_settings()

    # then
    assert result is not cached
    assert result == site_settings


def test_get_site_lookup_by_site_id(settings):
    # given
    site_id = 7
    settings.SITE_ID = site_id

    # when
    result = get_site_lookup()

    # then
    assert result == SiteLookup(site_id=site_id, host=None)


def test_get_site_lookup_by_request_host(settings, rf):
    # given
    settings.SITE_ID = None
    host = "example.com"
    settings.ALLOWED_HOSTS += [host]
    request = rf.get("/", HTTP_HOST=host)

    # when
    result = get_site_lookup(request)

    # then
    assert result == SiteLookup(site_id=None, host=host)


def test_site_settings_default_from_email(site_settings, settings):
    # given
    site_settings.default_mail_sender_address = None

    # when & then
    assert site_settings.default_from_email == settings.DEFAULT_FROM_EMAIL
    settings.DEFAULT_FROM_EMAIL = None
    with pytest.raises(ImproperlyConfigured):
        _x = site_settings.default_from_email
