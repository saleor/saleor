import json
from collections.abc import Callable
from typing import Any

import meteorjson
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


def _get_json_decoder() -> Callable[..., Any]:
    match settings.JSON_DECODER:
        case "builtin":
            return json.loads
        case "meteorjson":
            return meteorjson.loads
    raise ImproperlyConfigured("Unknown JSON decoding mode", settings.JSON_DECODER)


def _get_json_encoder() -> Callable[..., str]:
    match settings.JSON_ENCODER:
        case "builtin":
            return json.dumps
        case "meteorjson":
            return _serialize_meteorjson
    raise ImproperlyConfigured("Unknown JSON encoding mode", settings.JSON_ENCODER)


def json_decode(body: str | bytes, **opts) -> Any:
    if isinstance(body, bytes):
        body = body.decode("utf-8")
    return _get_json_decoder()(body, **opts)


def json_encode(data: Any, **opts) -> str:
    return _get_json_encoder()(data, **opts)
