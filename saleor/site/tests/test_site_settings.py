import pytest
from django.core.exceptions import ImproperlyConfigured

from ..utils import fetch_current_site, fetch_current_site_settings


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
    with pytest.raises(ImproperlyConfigured):
        fetch_current_site()


def test_site_settings_default_from_email(site_settings, settings):
    site_settings.default_mail_sender_address = None
    assert site_settings.default_from_email == settings.DEFAULT_FROM_EMAIL
    settings.DEFAULT_FROM_EMAIL = None
    with pytest.raises(ImproperlyConfigured):
        _x = site_settings.default_from_email
