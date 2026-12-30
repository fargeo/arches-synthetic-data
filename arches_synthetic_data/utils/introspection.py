"""Read the structure of an Arches project's resource models.

Only published (non-draft) resource models are considered, and the system
settings model is always excluded.
"""

from collections import defaultdict
from dataclasses import dataclass, field

from arches.app.models.system_settings import settings

from arches.app.models.models import CardModel, GraphModel, Node, NodeGroup

SEMANTIC_DATATYPE = "semantic"


@dataclass
class NodeSchema:
    nodeid: str
    nodegroupid: str
    name: str
    alias: str
    datatype: str
    config: dict
    isrequired: bool


@dataclass
class NodegroupSchema:
    nodegroupid: str
    name: str
    cardinality: str
    parent_nodegroupid: str | None
    depth: int
    sortorder: int
    alias: str = ""
    nodes: list[NodeSchema] = field(default_factory=list)

    @property
    def allows_multiple_tiles(self) -> bool:
        return self.cardinality == "n"


@dataclass
class ResourceModelSchema:
    graphid: str
    name: str
    slug: str
    is_active: bool
    nodegroups: list[NodegroupSchema] = field(default_factory=list)

    def child_nodegroups(self, parent_nodegroupid: str | None):
        return [
            nodegroup
            for nodegroup in self.nodegroups
            if nodegroup.parent_nodegroupid == parent_nodegroupid
        ]


def resource_model_queryset():
    return (
        GraphModel.objects.filter(
            isresource=True,
            source_identifier__isnull=True,
            publication__isnull=False,
        )
        .exclude(pk=settings.SYSTEM_SETTINGS_RESOURCE_MODEL_ID)
        .order_by("slug")
    )


def load_resource_models(graph_ids=None) -> list[ResourceModelSchema]:
    """Return the resource models with their nodegroups in tree order
    (each parent followed by its children) and the nodes of each nodegroup."""
    graphs = resource_model_queryset()
    if graph_ids is not None:
        graphs = graphs.filter(pk__in=graph_ids)
    graphs = list(graphs)
    if not graphs:
        return []

    nodes = Node.objects.filter(
        graph__in=graphs,
        source_identifier__isnull=True,
        nodegroup__isnull=False,
    ).order_by("sortorder", "name")

    nodes_by_nodegroup = defaultdict(list)
    graph_by_nodegroup = {}
    grouping_node_names = {}
    grouping_node_aliases = {}
    for node in nodes:
        nodegroupid = str(node.nodegroup_id)
        graph_by_nodegroup[nodegroupid] = str(node.graph_id)
        if node.pk == node.nodegroup_id:
            grouping_node_names[nodegroupid] = node.name
            grouping_node_aliases[nodegroupid] = node.alias or ""
        if node.datatype == SEMANTIC_DATATYPE:
            continue
        nodes_by_nodegroup[nodegroupid].append(
            NodeSchema(
                nodeid=str(node.pk),
                nodegroupid=nodegroupid,
                name=node.name,
                alias=node.alias or "",
                datatype=node.datatype,
                config=dict(node.config or {}),
                isrequired=node.isrequired,
            )
        )

    cards = {
        str(card.nodegroup_id): card
        for card in CardModel.objects.filter(
            graph__in=graphs, source_identifier__isnull=True
        )
    }

    nodegroups_by_graph = defaultdict(list)
    for nodegroup in NodeGroup.objects.filter(pk__in=graph_by_nodegroup.keys()):
        nodegroupid = str(nodegroup.pk)
        card = cards.get(nodegroupid)
        card_name = str(card.name) if card and card.name else ""
        nodegroups_by_graph[graph_by_nodegroup[nodegroupid]].append(
            NodegroupSchema(
                nodegroupid=nodegroupid,
                name=card_name or grouping_node_names.get(nodegroupid, nodegroupid),
                cardinality=nodegroup.cardinality or "1",
                parent_nodegroupid=(
                    str(nodegroup.parentnodegroup_id)
                    if nodegroup.parentnodegroup_id
                    else None
                ),
                depth=0,
                sortorder=(card.sortorder if card and card.sortorder else 0),
                alias=grouping_node_aliases.get(nodegroupid, ""),
                nodes=nodes_by_nodegroup.get(nodegroupid, []),
            )
        )

    return [
        ResourceModelSchema(
            graphid=str(graph.pk),
            name=str(graph.name),
            slug=graph.slug or "",
            is_active=graph.is_active,
            nodegroups=_order_as_tree(nodegroups_by_graph.get(str(graph.pk), [])),
        )
        for graph in graphs
    ]


def _order_as_tree(nodegroups: list[NodegroupSchema]) -> list[NodegroupSchema]:
    known_ids = {nodegroup.nodegroupid for nodegroup in nodegroups}
    children = defaultdict(list)
    for nodegroup in nodegroups:
        parent = nodegroup.parent_nodegroupid
        children[parent if parent in known_ids else None].append(nodegroup)
    for siblings in children.values():
        siblings.sort(key=lambda nodegroup: (nodegroup.sortorder, nodegroup.name))

    ordered = []

    def visit(parent_nodegroupid, depth):
        for nodegroup in children.get(parent_nodegroupid, []):
            nodegroup.depth = depth
            if depth == 0:
                nodegroup.parent_nodegroupid = None
            ordered.append(nodegroup)
            visit(nodegroup.nodegroupid, depth + 1)

    visit(None, 0)
    return ordered
