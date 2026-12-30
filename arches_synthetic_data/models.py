import uuid

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from arches.app.models.models import GraphModel, NodeGroup

DEFAULT_RESOURCE_COUNT = 1
DEFAULT_TILE_COUNT = 1


class ResourceModelMockConfig(models.Model):
    """How many mock resources to generate for a resource model.

    A resource model without a row uses DEFAULT_RESOURCE_COUNT.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    graph = models.OneToOneField(
        GraphModel,
        db_column="graphid",
        on_delete=models.CASCADE,
        related_name="mock_data_config",
    )
    resource_count = models.PositiveIntegerField(
        default=DEFAULT_RESOURCE_COUNT, validators=[MinValueValidator(0)]
    )

    class Meta:
        db_table = "arches_synthetic_data_resource_model_config"
        verbose_name = _("resource model mock data configuration")

    def __str__(self):
        return f"{self.graph_id}: {self.resource_count}"


class NodegroupMockConfig(models.Model):
    """How many tiles to generate for a nodegroup.

    For a top-level nodegroup the count is per resource; for a nested
    nodegroup it is per parent tile. A nodegroup without a row uses
    DEFAULT_TILE_COUNT.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    resource_model_config = models.ForeignKey(
        ResourceModelMockConfig,
        on_delete=models.CASCADE,
        related_name="nodegroup_configs",
    )
    nodegroup = models.ForeignKey(
        NodeGroup,
        db_column="nodegroupid",
        on_delete=models.CASCADE,
        related_name="+",
    )
    tile_count = models.PositiveIntegerField(
        default=DEFAULT_TILE_COUNT, validators=[MinValueValidator(0)]
    )

    class Meta:
        db_table = "arches_synthetic_data_nodegroup_config"
        verbose_name = _("nodegroup mock data configuration")
        constraints = [
            models.UniqueConstraint(
                fields=["resource_model_config", "nodegroup"],
                name="arches_synthetic_data_unique_nodegroup_per_model",
            )
        ]

    def __str__(self):
        return f"{self.nodegroup_id}: {self.tile_count}"

    def clean(self):
        if self.nodegroup.cardinality == "1" and self.tile_count > 1:
            raise ValidationError(
                {
                    "tile_count": _(
                        "A nodegroup with cardinality 1 allows at most one tile."
                    )
                }
            )
