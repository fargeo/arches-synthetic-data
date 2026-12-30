"""Mock tile values, one generator per Arches datatype.

A generator receives the node and a GenerationContext and returns a value in
the shape Arches stores in tile data, or None to leave the node empty.
Datatypes without a generator (file-list, annotation, node-value, ...) are
left empty. Register more with ``@register("my-datatype")``.
"""

import datetime
import random
import uuid
from collections.abc import Callable

from django.conf import settings
from django.utils.translation import get_language

from arches.app.models.models import Language, ResourceInstance
from arches.app.models.system_settings import settings as system_settings

from arches_synthetic_data.utils.introspection import NodeSchema

WORDS = (
    "amber atlas basalt beacon birch canyon cedar cobalt coral delta ember "
    "fable falcon fern garnet glacier harbor heron indigo ivory juniper kestrel "
    "lagoon lantern maple marble meadow mesa nimbus oak obsidian onyx orchard "
    "prairie quarry quartz raven reef river saffron sage sierra slate spruce "
    "summit tundra umber valley vellum willow wren yarrow zephyr"
).split()

EXISTING_RESOURCE_SAMPLE_SIZE = 200
DEFAULT_PYTHON_DATE_FORMAT = "%Y-%m-%d"
JAVASCRIPT_TO_PYTHON_DATE_FORMATS = {
    "YYYY-MM-DD HH:mm:ssZ": "%Y-%m-%d %H:%M:%S%z",
    "YYYY-MM-DD": "%Y-%m-%d",
    "YYYY-MM": "%Y-%m",
    "YYYY": "%Y",
}


class GenerationContext:
    """State shared across a generation run: the random source, the ids of
    the resources being generated, and cached lookups of vocabulary data."""

    def __init__(self, rng: random.Random, mock_resource_ids: dict[str, list[str]]):
        self.rng = rng
        self.mock_resource_ids = mock_resource_ids
        self.current_resourceinstanceid: str | None = None
        self._cache: dict = {}
        self.language_code, self.language_direction = self._default_language()

    def cached(self, key, loader: Callable):
        if key not in self._cache:
            self._cache[key] = loader()
        return self._cache[key]

    def new_uuid(self) -> uuid.UUID:
        return uuid.UUID(int=self.rng.getrandbits(128), version=4)

    def words(self, minimum: int = 1, maximum: int = 3) -> str:
        return " ".join(
            self.rng.choice(WORDS) for _ in range(self.rng.randint(minimum, maximum))
        )

    def _default_language(self) -> tuple[str, str]:
        code = (get_language() or settings.LANGUAGE_CODE or "en").split("-")[0]
        language = (
            Language.objects.filter(code=code).first()
            or Language.objects.filter(isdefault=True).first()
        )
        if language is None:
            return code, "ltr"
        return language.code, language.default_direction or "ltr"


ValueGenerator = Callable[[NodeSchema, GenerationContext], object]
_GENERATORS: dict[str, ValueGenerator] = {}


def register(*datatypes: str):
    def decorator(function: ValueGenerator) -> ValueGenerator:
        for datatype in datatypes:
            _GENERATORS[datatype] = function
        return function

    return decorator


def generate_value(node: NodeSchema, context: GenerationContext):
    generator = _GENERATORS.get(node.datatype)
    if generator is None:
        return None
    return generator(node, context)


def supported_datatypes() -> list[str]:
    return sorted(_GENERATORS)


def _pick_some(context: GenerationContext, options: list, multiple: bool) -> list:
    if not options:
        return []
    count = context.rng.randint(1, min(3, len(options))) if multiple else 1
    return context.rng.sample(options, count)


@register("string")
def string_value(node, context):
    return {
        context.language_code: {
            "value": context.words(),
            "direction": context.language_direction,
        }
    }


@register("non-localized-string")
def non_localized_string_value(node, context):
    return context.words()


@register("number")
def number_value(node, context):
    return round(context.rng.uniform(0, 1000), 2)


@register("boolean")
def boolean_value(node, context):
    return context.rng.choice([True, False])


def _random_date(context: GenerationContext) -> datetime.datetime:
    start = datetime.datetime(1800, 1, 1, tzinfo=datetime.timezone.utc)
    end = datetime.datetime(2025, 12, 31, tzinfo=datetime.timezone.utc)
    seconds = context.rng.randint(0, int((end - start).total_seconds()))
    return start + datetime.timedelta(seconds=seconds)


@register("date")
def date_value(node, context):
    python_format = JAVASCRIPT_TO_PYTHON_DATE_FORMATS.get(
        node.config.get("dateFormat"), DEFAULT_PYTHON_DATE_FORMAT
    )
    return _random_date(context).strftime(python_format)


@register("edtf")
def edtf_value(node, context):
    moment = _random_date(context)
    precision = context.rng.choice(["year", "month", "day", "interval"])
    if precision == "year":
        return f"{moment.year:04d}"
    if precision == "month":
        return f"{moment.year:04d}-{moment.month:02d}"
    if precision == "day":
        return moment.strftime("%Y-%m-%d")
    return f"{moment.year:04d}/{moment.year + context.rng.randint(1, 50):04d}"


@register("geojson-feature-collection")
def geojson_value(node, context):
    min_x, min_y, max_x, max_y = _bounds()
    longitude = round(context.rng.uniform(min_x, max_x), 6)
    latitude = round(context.rng.uniform(min_y, max_y), 6)
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "id": context.new_uuid().hex,
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [longitude, latitude]},
                "properties": {},
            }
        ],
    }


def _bounds() -> tuple[float, float, float, float]:
    """The project's DEFAULT_BOUNDS polygon as (min_x, min_y, max_x, max_y),
    falling back to the whole world."""
    bounds = getattr(settings, "DEFAULT_BOUNDS", None)
    try:
        coordinates = [
            point
            for feature in bounds["features"]
            for ring in feature["geometry"]["coordinates"]
            for point in ring
        ]
        xs = [point[0] for point in coordinates]
        ys = [point[1] for point in coordinates]
        return min(xs), min(ys), max(xs), max(ys)
    except (KeyError, TypeError, ValueError, IndexError):
        return -180.0, -85.0, 180.0, 85.0


@register("url")
def url_value(node, context):
    slug = context.words(2, 3).replace(" ", "-")
    return {"url": f"https://example.org/{slug}", "url_label": context.words()}


@register("json")
def json_value(node, context):
    return {"mock": True, "note": context.words()}


@register("domain-value", "domain-value-list")
def domain_value(node, context):
    option_ids = [
        option["id"] for option in node.config.get("options") or [] if "id" in option
    ]
    chosen = _pick_some(context, option_ids, node.datatype == "domain-value-list")
    if not chosen:
        return None
    return chosen if node.datatype == "domain-value-list" else chosen[0]


@register("concept", "concept-list")
def concept_value(node, context):
    collection_id = node.config.get("rdmCollection")
    if not collection_id:
        return None
    value_ids = context.cached(
        ("concept", collection_id), lambda: _concept_value_ids(collection_id)
    )
    chosen = _pick_some(context, value_ids, node.datatype == "concept-list")
    if not chosen:
        return None
    return chosen if node.datatype == "concept-list" else chosen[0]


def _concept_value_ids(collection_id: str) -> list[str]:
    from arches.app.models.concept import Concept

    rows = Concept().get_child_collections(collection_id, columns="valueidto::text")
    return [row[0] for row in rows if row and row[0]]


@register("reference")
def reference_value(node, context):
    list_id = node.config.get("controlledList")
    if not list_id:
        return None
    tile_values = context.cached(
        ("reference", list_id), lambda: _reference_tile_values(list_id)
    )
    chosen = _pick_some(context, tile_values, bool(node.config.get("multiValue")))
    return chosen or None


def _reference_tile_values(list_id: str) -> list[dict]:
    from arches.extensions.controlled_lists.models import ListItem

    items = ListItem.objects.filter(list_id=list_id).prefetch_related(
        "list_item_values"
    )
    return [item.build_tile_value() for item in items]


@register("language")
def language_value(node, context):
    codes = context.cached(
        ("language",), lambda: list(Language.objects.values_list("code", flat=True))
    )
    return context.rng.choice(codes) if codes else None


@register("resource-instance", "resource-instance-list")
def resource_instance_value(node, context):
    graph_configs = node.config.get("graphs") or []
    targets = []
    for graph_config in graph_configs or [{}]:
        graphid = graph_config.get("graphid")
        for resourceid in _candidate_resource_ids(graphid, context):
            targets.append((resourceid, graph_config))
    if context.current_resourceinstanceid and len(targets) > 1:
        targets = [
            target
            for target in targets
            if target[0] != context.current_resourceinstanceid
        ]
    chosen = _pick_some(context, targets, node.datatype == "resource-instance-list")
    if not chosen:
        return None
    return [
        {
            "resourceId": resourceid,
            "relationship": _relationship(graph_config, "relationship"),
            "inverseRelationship": _relationship(graph_config, "inverseRelationship"),
            "resourceXresourceId": str(context.new_uuid()),
        }
        for resourceid, graph_config in chosen
    ]


def _relationship(graph_config: dict, key: str) -> str:
    legacy_keys = {
        "relationship": "ontologyProperty",
        "inverseRelationship": "inverseOntologyProperty",
    }
    return graph_config.get(key) or graph_config.get(legacy_keys[key]) or ""


def _candidate_resource_ids(graphid: str | None, context: GenerationContext):
    """Prefer resources generated in this run; fall back to a sample of
    resources already in the database."""
    if graphid:
        mock_ids = context.mock_resource_ids.get(str(graphid), [])
    else:
        mock_ids = [
            resourceid
            for resource_ids in context.mock_resource_ids.values()
            for resourceid in resource_ids
        ]
    if mock_ids:
        return mock_ids
    return context.cached(
        ("existing-resources", graphid), lambda: _existing_resource_ids(graphid)
    )


def _existing_resource_ids(graphid: str | None) -> list[str]:
    resources = ResourceInstance.objects.all()
    if graphid:
        resources = resources.filter(graph_id=graphid)
    else:
        resources = resources.exclude(
            graph_id=system_settings.SYSTEM_SETTINGS_RESOURCE_MODEL_ID
        )
    return [
        str(resourceid)
        for resourceid in resources.values_list("pk", flat=True)[
            :EXISTING_RESOURCE_SAMPLE_SIZE
        ]
    ]
