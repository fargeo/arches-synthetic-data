"""Resource and tile counts: defaults, persistence, and the JSON document
used by the API and by the exported configuration file.

Configuration document::

    {
        "format": "arches-synthetic-data-configuration",
        "version": 1,
        "resource_models": [
            {
                "graphid": "<uuid>",
                "name": "Person",
                "slug": "person",
                "resource_count": 1,
                "nodegroups": [
                    {
                        "nodegroupid": "<uuid>",
                        "name": "Names",
                        "parent_nodegroupid": null,
                        "cardinality": "n",
                        "depth": 0,
                        "tile_count": 1
                    }
                ]
            }
        ]
    }

A nested nodegroup's tile_count is per parent tile.
"""

from dataclasses import dataclass, field

from django.conf import settings
from django.db import transaction
from django.utils.translation import gettext as _

from arches_synthetic_data.models import (
    DEFAULT_RESOURCE_COUNT,
    DEFAULT_TILE_COUNT,
    NodegroupMockConfig,
    ResourceModelMockConfig,
)
from arches_synthetic_data.utils.introspection import (
    ResourceModelSchema,
    load_resource_models,
)

CONFIGURATION_FORMAT = "arches-synthetic-data-configuration"
CONFIGURATION_VERSION = 1


def max_resource_count() -> int:
    return getattr(settings, "MOCK_DATA_MAX_RESOURCES_PER_MODEL", 10000)


def max_tile_count() -> int:
    return getattr(settings, "MOCK_DATA_MAX_TILES_PER_NODEGROUP", 100)


class ConfigurationError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass
class MockDataCounts:
    """Resource counts keyed by graph id and tile counts keyed by
    (graph id, nodegroup id). Missing keys fall back to the defaults."""

    resource_counts: dict[str, int] = field(default_factory=dict)
    tile_counts: dict[tuple[str, str], int] = field(default_factory=dict)

    def resource_count(self, graphid: str) -> int:
        return self.resource_counts.get(graphid, DEFAULT_RESOURCE_COUNT)

    def tile_count(self, graphid: str, nodegroupid: str) -> int:
        return self.tile_counts.get((graphid, nodegroupid), DEFAULT_TILE_COUNT)


def load_saved_counts() -> MockDataCounts:
    counts = MockDataCounts()
    for config in ResourceModelMockConfig.objects.all():
        counts.resource_counts[str(config.graph_id)] = config.resource_count
    for config in NodegroupMockConfig.objects.select_related("resource_model_config"):
        key = (str(config.resource_model_config.graph_id), str(config.nodegroup_id))
        counts.tile_counts[key] = config.tile_count
    return counts


def build_configuration_document(
    resource_models: list[ResourceModelSchema],
    counts: MockDataCounts,
    include_nodes: bool = False,
) -> dict:
    document_models = []
    for resource_model in resource_models:
        nodegroups = []
        for nodegroup in resource_model.nodegroups:
            entry = {
                "nodegroupid": nodegroup.nodegroupid,
                "name": nodegroup.name,
                "parent_nodegroupid": nodegroup.parent_nodegroupid,
                "cardinality": nodegroup.cardinality,
                "depth": nodegroup.depth,
                "tile_count": counts.tile_count(
                    resource_model.graphid, nodegroup.nodegroupid
                ),
            }
            if include_nodes:
                entry["nodes"] = [
                    {"alias": node.alias, "name": node.name, "datatype": node.datatype}
                    for node in nodegroup.nodes
                ]
            nodegroups.append(entry)
        document_models.append(
            {
                "graphid": resource_model.graphid,
                "name": resource_model.name,
                "slug": resource_model.slug,
                "is_active": resource_model.is_active,
                "resource_count": counts.resource_count(resource_model.graphid),
                "nodegroups": nodegroups,
            }
        )
    return {
        "format": CONFIGURATION_FORMAT,
        "version": CONFIGURATION_VERSION,
        "limits": {
            "max_resource_count": max_resource_count(),
            "max_tile_count": max_tile_count(),
        },
        "resource_models": document_models,
    }


def get_configuration_document(include_nodes: bool = False) -> dict:
    return build_configuration_document(
        load_resource_models(), load_saved_counts(), include_nodes=include_nodes
    )


def parse_configuration_document(
    document: dict, resource_models: list[ResourceModelSchema]
) -> MockDataCounts:
    """Validate a configuration document against the project's resource
    models and return its counts. Entries for models or nodegroups that no
    longer exist are reported as errors."""
    errors = []
    if not isinstance(document, dict):
        raise ConfigurationError([_("The configuration must be a JSON object.")])
    if document.get("format", CONFIGURATION_FORMAT) != CONFIGURATION_FORMAT:
        errors.append(_("This file is not an Arches mock data configuration."))
    entries = document.get("resource_models")
    if not isinstance(entries, list):
        errors.append(_("The configuration must include a resource_models list."))
        raise ConfigurationError(errors)

    models_by_id = {model.graphid: model for model in resource_models}
    counts = MockDataCounts()
    for entry in entries:
        graphid = str(entry.get("graphid", ""))
        resource_model = models_by_id.get(graphid)
        if resource_model is None:
            errors.append(
                _("Unknown resource model: {graphid}").format(graphid=graphid)
            )
            continue
        resource_count = entry.get("resource_count", DEFAULT_RESOURCE_COUNT)
        if _valid_count(resource_count, max_resource_count()):
            counts.resource_counts[graphid] = resource_count
        else:
            errors.append(
                _(
                    "{model}: resource count must be a whole number from 0 to {maximum}."
                ).format(model=resource_model.name, maximum=max_resource_count())
            )

        nodegroups_by_id = {
            nodegroup.nodegroupid: nodegroup for nodegroup in resource_model.nodegroups
        }
        for nodegroup_entry in entry.get("nodegroups") or []:
            nodegroupid = str(nodegroup_entry.get("nodegroupid", ""))
            nodegroup = nodegroups_by_id.get(nodegroupid)
            if nodegroup is None:
                errors.append(
                    _("{model}: unknown nodegroup {nodegroupid}").format(
                        model=resource_model.name, nodegroupid=nodegroupid
                    )
                )
                continue
            tile_count = nodegroup_entry.get("tile_count", DEFAULT_TILE_COUNT)
            maximum = max_tile_count() if nodegroup.allows_multiple_tiles else 1
            if _valid_count(tile_count, maximum):
                counts.tile_counts[(graphid, nodegroupid)] = tile_count
            else:
                errors.append(
                    _(
                        "{model} / {nodegroup}: tile count must be a whole number from 0 to {maximum}."
                    ).format(
                        model=resource_model.name,
                        nodegroup=nodegroup.name,
                        maximum=maximum,
                    )
                )

    if errors:
        raise ConfigurationError(errors)
    return counts


def _valid_count(value, maximum: int) -> bool:
    return (
        isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= maximum
    )


@transaction.atomic
def save_counts(counts: MockDataCounts) -> None:
    """Persist counts. Values equal to the default are stored too, so an
    explicit choice survives a later change of default."""
    graph_ids = set(counts.resource_counts) | {
        graphid for graphid, _nodegroupid in counts.tile_counts
    }
    model_configs = {
        str(config.graph_id): config
        for config in ResourceModelMockConfig.objects.filter(graph_id__in=graph_ids)
    }
    for graphid in graph_ids:
        config = model_configs.get(graphid)
        resource_count = counts.resource_count(graphid)
        if config is None:
            model_configs[graphid] = ResourceModelMockConfig.objects.create(
                graph_id=graphid, resource_count=resource_count
            )
        elif config.resource_count != resource_count:
            config.resource_count = resource_count
            config.save(update_fields=["resource_count"])

    for (graphid, nodegroupid), tile_count in counts.tile_counts.items():
        NodegroupMockConfig.objects.update_or_create(
            resource_model_config=model_configs[graphid],
            nodegroup_id=nodegroupid,
            defaults={"tile_count": tile_count},
        )


@transaction.atomic
def reset_counts() -> None:
    ResourceModelMockConfig.objects.all().delete()
