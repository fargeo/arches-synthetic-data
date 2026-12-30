"""Generate mock resources and tiles from resource model schemas and counts.

Resource ids for every model are drawn before any tiles are built, so
resource-instance nodes can point at other mock resources in the same run.
With a seed, the output is reproducible for an unchanged project.
"""

import random
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

from arches_synthetic_data.utils.configuration import MockDataCounts
from arches_synthetic_data.utils.introspection import (
    NodegroupSchema,
    ResourceModelSchema,
)
from arches_synthetic_data.utils.value_generators import (
    GenerationContext,
    generate_value,
)


@dataclass
class MockResource:
    resourceinstanceid: str
    graphid: str


@dataclass
class MockTile:
    tileid: str
    resourceinstanceid: str
    nodegroupid: str
    parenttileid: str | None
    sortorder: int
    data: dict


class MockDataGenerator:
    def __init__(
        self,
        resource_models: list[ResourceModelSchema],
        counts: MockDataCounts,
        seed: int | None = None,
    ):
        self.resource_models = resource_models
        self.counts = counts
        self.seed = seed
        self.rng = random.Random(seed)
        self.resources = self._draw_resources()
        self.context = GenerationContext(
            self.rng,
            mock_resource_ids={
                resource_model.graphid: [
                    resource.resourceinstanceid
                    for resource in self.resources
                    if resource.graphid == resource_model.graphid
                ]
                for resource_model in resource_models
            },
        )

    def _draw_resources(self) -> list[MockResource]:
        return [
            MockResource(
                resourceinstanceid=str(self._uuid()),
                graphid=resource_model.graphid,
            )
            for resource_model in self.resource_models
            for _index in range(self.counts.resource_count(resource_model.graphid))
        ]

    def _uuid(self) -> uuid.UUID:
        return uuid.UUID(int=self.rng.getrandbits(128), version=4)

    def tiles(self) -> Iterator[MockTile]:
        """Yield tiles resource by resource, each parent before its children."""
        models_by_id = {model.graphid: model for model in self.resource_models}
        for resource in self.resources:
            resource_model = models_by_id[resource.graphid]
            self.context.current_resourceinstanceid = resource.resourceinstanceid
            yield from self._tiles_for(resource, resource_model, None, None)

    def _tiles_for(
        self,
        resource: MockResource,
        resource_model: ResourceModelSchema,
        parent_nodegroupid: str | None,
        parenttileid: str | None,
    ) -> Iterator[MockTile]:
        for nodegroup in resource_model.child_nodegroups(parent_nodegroupid):
            tile_count = self.counts.tile_count(
                resource_model.graphid, nodegroup.nodegroupid
            )
            if not nodegroup.allows_multiple_tiles:
                tile_count = min(tile_count, 1)
            for sortorder in range(tile_count):
                tile = MockTile(
                    tileid=str(self.context.new_uuid()),
                    resourceinstanceid=resource.resourceinstanceid,
                    nodegroupid=nodegroup.nodegroupid,
                    parenttileid=parenttileid,
                    sortorder=sortorder,
                    data=self._tile_data(nodegroup),
                )
                yield tile
                yield from self._tiles_for(
                    resource, resource_model, nodegroup.nodegroupid, tile.tileid
                )

    def _tile_data(self, nodegroup: NodegroupSchema) -> dict:
        return {
            node.nodeid: generate_value(node, self.context) for node in nodegroup.nodes
        }
