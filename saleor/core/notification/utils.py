from django.contrib.staticfiles.storage import staticfiles_storage

from ...site.utils import fetch_current_site
from ..utils import build_absolute_uri, get_domain

LOGO_URL = "images/saleor-logo-sign.png"


def get_site_context():
    site = fetch_current_site()
    domain = get_domain(site)
    site_context = {
        "domain": domain,
        "site_name": site.name,
        "logo_url": build_absolute_uri(staticfiles_storage.url(LOGO_URL), domain),
    }
    return site_context
