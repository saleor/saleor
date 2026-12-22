import json
from collections.abc import Callable
from typing import Any

import jiter
import meteorjson
import pydantic_core
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.serializers.json import DjangoJSONEncoder
from django.core.serializers.json import Serializer as JsonSerializer
from measurement.measures import Weight
from prices import Money

MONEY_TYPE = "Money"


class Serializer(JsonSerializer):
    def _init_options(self):
        super()._init_options()  # type: ignore[misc] # private method
        self.json_kwargs["cls"] = CustomJsonEncoder


class CustomJsonEncoder(DjangoJSONEncoder):
    def default(self, obj):
        if isinstance(obj, Money):
            return {"_type": MONEY_TYPE, "amount": obj.amount, "currency": obj.currency}
        # Mirror implementation of django_measurement.MeasurementField.value_to_string
        if isinstance(obj, Weight):
            return f"{obj.value}:{obj.unit}"
        return super().default(obj)


def _serialize_meteorjson(s: Any, **opts) -> str:
    opts.setdefault("option", meteorjson.OPT_UTC_Z)
    return meteorjson.dumps(s, **opts).decode("utf-8")


def _serialize_pydantic_core(s: Any, **opts) -> str:
    """Serialize a Python object into a JSON string.

    This uses the pydantic_core backend instead of jiter due to jiter's ``to_json``
    function not supporting ``fallback``/``default`` argument.
    """

    # Renames `default` to `fallback` if set as Pydantic doesn't use the same naming
    default = opts.pop("default", None)
    if default is not None:
        opts["fallback"] = default

    return pydantic_core.to_json(s, **opts).decode("utf-8")


def _get_json_decoder() -> Callable[..., Any]:
    match settings.JSON_DECODER:
        case "builtin":
            return json.loads
        case "jiter":
            return jiter.from_json
        case "meteorjson":
            return meteorjson.loads
    raise ImproperlyConfigured("Unknown JSON decoding mode", settings.JSON_DECODER)


def _get_json_encoder() -> Callable[..., str]:
    match settings.JSON_ENCODER:
        case "builtin":
            return json.dumps
        case "pydantic_core":
            return _serialize_pydantic_core
        case "meteorjson":
            return _serialize_meteorjson
    raise ImproperlyConfigured("Unknown JSON encoding mode", settings.JSON_ENCODER)


def json_decode(body: str | bytes, **opts) -> Any:
    """Decode a given JSON body into a Python representation.

    This function can raise:
    - json.JSONDecodeError
    - ValueError
    - UnicodeEncodeError
    """
    if settings.JSON_DECODER == "jiter":
        opts.setdefault("allow_inf_nan", False)
        if isinstance(body, str):
            # Jiter only accepts bytes while other backends allow both str & bytes
            body = body.encode("utf-8")
    return _get_json_decoder()(body, **opts)


def json_encode(data: Any, **opts) -> str:
    """Encode a given Python object into a JSON representation.

    This function can raise:
    - json.JSONEncodeError
    - pydantic_core.PydanticSerializationError
    - ValueError
    - UnicodeEncodeError
    - UnicodeDecodeError
    """
    return _get_json_encoder()(data, **opts)
