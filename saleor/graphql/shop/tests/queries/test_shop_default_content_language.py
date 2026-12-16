from ....core.enums import LanguageCodeEnum
from ....tests.utils import get_graphql_content

SHOP_DEFAULT_CONTENT_LANGUAGE_QUERY = """
    query {
        shop {
            defaultContentLanguage {
                code
                language
            }
        }
    }
"""


def test_shop_default_content_language_not_set(api_client, site_settings):
    # given
    assert site_settings.default_content_language is None

    # when
    response = api_client.post_graphql(SHOP_DEFAULT_CONTENT_LANGUAGE_QUERY)
    content = get_graphql_content(response)

    # then
    assert content["data"]["shop"]["defaultContentLanguage"] is None


def test_shop_default_content_language(api_client, site_settings):
    # given
    site_settings.default_content_language = LanguageCodeEnum.PT_BR.value
    site_settings.save(update_fields=["default_content_language"])

    # when
    response = api_client.post_graphql(SHOP_DEFAULT_CONTENT_LANGUAGE_QUERY)
    content = get_graphql_content(response)

    # then
    assert content["data"]["shop"]["defaultContentLanguage"] == {
        "code": LanguageCodeEnum.PT_BR.name,
        "language": "Portuguese (Brazil)",
    }
