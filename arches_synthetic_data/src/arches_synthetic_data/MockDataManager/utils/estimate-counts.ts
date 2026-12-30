import type {
    NodegroupConfiguration,
    ResourceModelConfiguration,
} from "@/arches_synthetic_data/MockDataManager/types.ts";

const SINGLE_TILE_CARDINALITY = "1";

export function effectiveTileCount(nodegroup: NodegroupConfiguration): number {
    return nodegroup.cardinality === SINGLE_TILE_CARDINALITY
        ? Math.min(nodegroup.tile_count, 1)
        : nodegroup.tile_count;
}

/** Tiles generated for one resource: nested counts multiply by the
 * number of parent tiles, and a nodegroup with 0 tiles skips its children. */
export function tilesPerResource(
    resourceModel: ResourceModelConfiguration,
): number {
    const childrenByParent = new Map<string | null, NodegroupConfiguration[]>();
    for (const nodegroup of resourceModel.nodegroups) {
        const siblings = childrenByParent.get(nodegroup.parent_nodegroupid);
        if (siblings) {
            siblings.push(nodegroup);
        } else {
            childrenByParent.set(nodegroup.parent_nodegroupid, [nodegroup]);
        }
    }

    function countUnder(
        parentNodegroupId: string | null,
        parentTileCount: number,
    ): number {
        let total = 0;
        for (const nodegroup of childrenByParent.get(parentNodegroupId) ?? []) {
            const tiles = effectiveTileCount(nodegroup) * parentTileCount;
            total += tiles + countUnder(nodegroup.nodegroupid, tiles);
        }
        return total;
    }

    return countUnder(null, 1);
}

export function estimateTotals(resourceModels: ResourceModelConfiguration[]): {
    resources: number;
    tiles: number;
} {
    return resourceModels.reduce(
        (totals, resourceModel) => ({
            resources: totals.resources + resourceModel.resource_count,
            tiles:
                totals.tiles +
                resourceModel.resource_count * tilesPerResource(resourceModel),
        }),
        { resources: 0, tiles: 0 },
    );
}
